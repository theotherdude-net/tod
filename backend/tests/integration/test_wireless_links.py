"""Links between access points and client devices, from the clients each access point reports."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.services import link_discovery_subscriber as links
from app.services import wireless_registration_subscriber as clients

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
MAC = "02:00:00:00:00:0{}"


def message(ap, *found, **fields):
    body = dict(
        device_id=str(ap.id),
        tenant_id=str(ap.tenant_id),
        collected_at="2026-12-25T12:00:00Z",
        registrations=[
            dict(interface="wlan1", mac_address=mac, signal_strength=signal)
            for mac, signal in found
        ],
        **fields,
    )
    return SimpleNamespace(
        subject=f"wireless.registrations.{ap.id}",
        data=json.dumps(body).encode(),
        ack=AsyncMock(),
        nak=AsyncMock(),
    )


@pytest_asyncio.fixture
async def radio(admin_session, service_engine, create_test_tenant, create_test_device, monkeypatch):
    db = admin_session
    factory = async_sessionmaker(service_engine, expire_on_commit=False)
    made = {}
    # Two organizations whose client devices have the same hardware addresses.
    for name in ("a", "b"):
        tenant = await create_test_tenant(db)
        ap, other, near, far = [
            await create_test_device(db, tenant.id, ip_address=f"192.0.2.{n}") for n in range(1, 5)
        ]
        for n, device in enumerate((near, far), 1):
            await db.execute(
                text("""INSERT INTO device_interfaces
                    (id,device_id,tenant_id,name,mac_address,type,running,updated_at)
                    VALUES(gen_random_uuid(),:d,:t,'wlan1',:m,'wlan',true,now())"""),
                dict(d=device.id, t=tenant.id, m=MAC.format(n)),
            )
        made[name] = SimpleNamespace(ap=ap, other=other, near=near, far=far, tenant=tenant)
    await db.commit()

    async def deliver(*messages, module=links):
        if hasattr(module, "_write_many"):
            from app.services.telemetry_consumer import process

            await process(list(messages), factory, module._write, module._write_many)
        else:  # the handler these tests were first run against
            monkeypatch.setattr(module, "AdminAsyncSessionLocal", factory)
            handler = (
                getattr(module, "on_wireless_registration_for_links", None)
                or module.on_wireless_registration
            )
            for msg in messages:
                await handler(msg)

    async def state(side):
        rows = await db.execute(
            text("""SELECT ap_device_id,cpe_device_id,signal_strength,state,missed_polls,client_mac
                FROM wireless_links WHERE tenant_id=:t ORDER BY client_mac,ap_device_id"""),
            dict(t=side.tenant.id),
        )
        found = [tuple(r) for r in rows]
        await db.commit()
        return found

    yield SimpleNamespace(**made, deliver=deliver, state=state, db=db)


@pytest_asyncio.fixture
async def link_pages(radio, client, test_app, auth_headers_factory):
    from app.routers.links import router

    test_app.include_router(router, prefix="/api")
    a, b, db = radio.a, radio.b, radio.db
    viewer = await auth_headers_factory(db, existing_tenant_id=a.tenant.id, role="viewer")
    for side in (a, b):
        side.site = await db.scalar(
            text("INSERT INTO sites(tenant_id,name) VALUES(:t,'Hill') RETURNING id"),
            {"t": side.tenant.id},
        )
        side.ap.site_id = side.near.site_id = side.site
    await db.commit()
    # Within A, a link can have both ends on Hill, either one there, or neither.
    await radio.deliver(
        message(a.ap, (MAC.format(1), -60), (MAC.format(2), -85)),
        message(a.other, (MAC.format(1), None), (MAC.format(2), -55)),
        message(b.ap, (MAC.format(1), -65)),
    )
    # A single poll can give links the same timestamp. Give each a distinct sort key.
    pairs = [(a.ap, a.near), (a.ap, a.far), (a.other, a.near), (a.other, a.far)]
    for age, (ap, client_device) in enumerate(pairs):
        await db.execute(
            text("""UPDATE wireless_links SET last_seen=now() - :age * interval '1 second'
                    WHERE tenant_id=:t AND ap_device_id=:ap AND cpe_device_id=:cpe"""),
            {"age": age, "t": a.tenant.id, "ap": ap.id, "cpe": client_device.id},
        )
    await db.commit()

    async def read(path="/links", *, tenant=a.tenant.id, status=200):
        response = await client.get(f"/api/tenants/{tenant}{path}", headers=viewer["headers"])
        assert response.status_code == status
        if status == 200:
            page = response.json()
            assert page == {"items": page["items"], "total": len(page["items"])}
            return page["items"]

    return read


async def test_wireless_links_api(radio, link_pages):
    a = radio.a
    both, ap, cpe, neither = await link_pages()
    assert set(both) == {
        "id",
        "ap_device_id",
        "cpe_device_id",
        "ap_hostname",
        "cpe_hostname",
        "interface",
        "client_mac",
        "signal_strength",
        "tx_ccq",
        "tx_rate",
        "rx_rate",
        "state",
        "missed_polls",
        "discovered_at",
        "last_seen",
    }
    assert both["ap_device_id"] == str(a.ap.id) and both["cpe_device_id"] == str(a.near.id)
    assert both["state"] == "active" and ap["state"] == "degraded"
    assert [both["ap_hostname"], both["cpe_hostname"]] == [a.ap.hostname, a.near.hostname]
    assert both["client_mac"] == MAC.format(1) and both["interface"] == "wlan1"
    assert both["signal_strength"] == -60 and cpe["signal_strength"] is None
    assert await link_pages("/links?state=degraded") == [ap]
    assert await link_pages(f"/links?device_id={a.ap.id}&state=active") == [both]
    assert await link_pages(f"/devices/{a.ap.id}/links") == [both, ap]
    assert await link_pages(f"/devices/{a.far.id}/links") == [ap, neither]
    assert await link_pages(f"/sites/{a.site}/links") == [both, ap, cpe]


async def test_wireless_links_isolation(radio, link_pages):
    from uuid import uuid4

    assert await link_pages(f"/sites/{uuid4()}/links") == []
    assert await link_pages(f"/devices/{uuid4()}/links") == []
    assert await link_pages(f"/sites/{radio.b.site}/links") == []
    assert await link_pages(f"/devices/{radio.b.ap.id}/links") == []
    await link_pages("/sites/invalid/links", status=422)
    await link_pages(tenant=radio.b.tenant.id, status=403)


async def test_known_clients_become_links_and_unknown_ones_do_not(radio):
    r = radio
    msg = message(r.a.ap, (MAC.format(1).upper(), -60), (MAC.format(2), -85), (MAC.format(9), -50))
    await r.deliver(msg, message(r.b.ap, (MAC.format(1), None)))
    msg.ack.assert_awaited_once()
    assert await r.state(r.a) == [
        (r.a.ap.id, r.a.near.id, -60, "active", 0, MAC.format(1)),
        (r.a.ap.id, r.a.far.id, -85, "degraded", 0, MAC.format(2)),
    ]
    # The same hardware address in the other organization is that organization's device.
    assert await r.state(r.b) == [(r.b.ap.id, r.b.near.id, None, "active", 0, MAC.format(1))]


async def test_missing_client_goes_down_after_three_polls_and_returns(radio):
    r = radio
    both = (MAC.format(1), -60), (MAC.format(2), -60)
    await r.deliver(message(r.a.ap, *both), message(r.a.other, both[1]))
    for missed, state in ((1, "active"), (2, "active"), (3, "down")):
        await r.deliver(message(r.a.ap, both[0]))
        seen = {(ap, cpe): (s, m) for ap, cpe, _, s, m, _ in await r.state(r.a)}
        assert seen[r.a.ap.id, r.a.far.id] == (state, missed)
        assert seen[r.a.ap.id, r.a.near.id] == ("active", 0)
        # What one access point does not see says nothing about another's links.
        assert seen[r.a.other.id, r.a.far.id] == ("active", 0)
    # A link that is down is not counted further.
    await r.deliver(message(r.a.ap, both[0]))
    assert (r.a.ap.id, r.a.far.id, -60, "down", 3, MAC.format(2)) in await r.state(r.a)
    await r.deliver(message(r.a.ap, *both))
    assert {row[3:5] for row in await r.state(r.a)} == {("active", 0)}


async def test_several_polls_of_one_access_point_count_one_by_one(radio):
    r = radio
    await r.deliver(message(r.a.ap, (MAC.format(1), -60), (MAC.format(2), -60)))
    unknown = (MAC.format(9), -50)
    await r.deliver(*(message(r.a.ap, unknown) for _ in range(4)))
    assert {row[3:5] for row in await r.state(r.a)} == {("down", 3)}


async def test_empty_report_changes_nothing(radio):
    r = radio
    await r.deliver(message(r.a.ap, (MAC.format(1), -60)))
    before = await r.state(r.a)
    empty = message(r.a.ap)
    await r.deliver(empty, message(r.a.other, (MAC.format(9), -50)))
    empty.ack.assert_awaited_once()
    assert await r.state(r.a) == before


async def test_link_down_for_a_day_is_stale(radio):
    r = radio
    await r.deliver(message(r.a.ap, (MAC.format(1), -60)), message(r.a.other, (MAC.format(2), -60)))
    await r.db.execute(
        text("""UPDATE wireless_links SET state='down',missed_polls=3,
            last_seen=now()-interval '25 hours' WHERE tenant_id=:t"""),
        dict(t=r.a.tenant.id),
    )
    await r.db.commit()
    await r.deliver(message(r.a.ap, (MAC.format(9), -50)))
    # Only the access point that reported is looked at.
    assert [(row[0], row[3]) for row in await r.state(r.a)] == [
        (r.a.ap.id, "stale"),
        (r.a.other.id, "down"),
    ]


async def test_clients_and_radio_figures_are_stored_for_each_device(radio):
    r = radio
    figures = [dict(interface="wlan1", noise_floor=-95, channel_width="20", tx_power=20,
                    registered_clients=2)]  # fmt: skip
    first = message(r.a.ap, (MAC.format(1), -60), (MAC.format(2), -61), rf_stats=figures)
    await r.deliver(first, message(r.b.ap, (MAC.format(1), -62)), module=clients)
    first.ack.assert_awaited_once()
    for side, signals, radios in ((r.a, [-60, -61], 1), (r.b, [-62], 0)):
        rows = await r.db.execute(
            text("""SELECT signal_strength FROM wireless_registrations
                WHERE tenant_id=:t AND device_id=:d ORDER BY mac_address"""),
            dict(t=side.tenant.id, d=side.ap.id),
        )
        assert rows.scalars().all() == signals
        stats = await r.db.scalar(
            text("SELECT count(*) FROM rf_monitor_stats WHERE tenant_id=:t"),
            dict(t=side.tenant.id),
        )
        assert stats == radios
    await r.db.commit()
