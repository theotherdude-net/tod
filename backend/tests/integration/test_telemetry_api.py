"""Source health, retention and unmatched senders through the real API and RLS."""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.config import settings
from app.routers import telemetry

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def api(
    test_app, client, admin_session, auth_headers_factory, create_test_device, monkeypatch
):
    monkeypatch.setattr(settings, "TOD_COLLECTOR", True)
    test_app.include_router(telemetry.router, prefix="/api")
    db = admin_session
    await db.execute(text("DELETE FROM telemetry_unmatched"))
    await db.execute(text("DELETE FROM collector_health"))
    owner = await auth_headers_factory(db, role="tenant_admin")
    viewer = await auth_headers_factory(db, role="viewer", existing_tenant_id=owner["tenant_id"])
    other = await auth_headers_factory(db, role="tenant_admin")
    root = await auth_headers_factory(db, role="super_admin")
    device = await create_test_device(db, owner["tenant_id"], ip_address="192.0.2.21")
    await db.commit()
    row = dict(tenant=owner["tenant_id"], device=device.id, now=datetime.now(UTC))

    async def bind(protocol="syslog"):
        await db.execute(
            text("""INSERT INTO telemetry_bindings
            (tenant_id,device_id,collector,path,listener,protocol,address,enabled)
            VALUES(:tenant,:device,'main','local',CAST(:p AS text),CAST(:p AS text),'192.0.2.21',true)"""),
            dict(row, p=protocol),
        )
        await db.commit()

    async def sources(who=owner, tenant=None):
        r = await client.get(
            f"/api/tenants/{tenant or owner['tenant_id']}/telemetry/sources", headers=who["headers"]
        )
        return (
            r
            if r.status_code != 200
            else {i["source"]: i for i in r.json()["items"]} | {"_": r.json()}
        )

    yield dict(
        row, db=db, client=client, owner=owner, viewer=viewer, other=other, root=root,
        bind=bind, sources=sources, base=f"/api/tenants/{owner['tenant_id']}/telemetry",
    )  # fmt: skip
    await db.rollback()
    for table in ("telemetry_events", "telemetry_usage", "telemetry_retention", "ingest_gaps"):
        await db.execute(text(f"DELETE FROM {table} WHERE tenant_id=:tenant"), row)
    await db.execute(text("DELETE FROM telemetry_unmatched"))
    await db.execute(text("DELETE FROM collector_health"))
    await db.commit()


async def test_three_states_and_the_numbers_behind_them(api):
    a = api
    got = await a["sources"]()
    assert set(got) == {"syslog", "trap", "flow", "_"}
    assert got["syslog"]["state"] == got["trap"]["state"] == "not_configured"
    assert got["flow"]["state"] == "not_configured"
    assert got["_"]["collector_seen"] is None and got["_"]["next"] is None

    await a["bind"]()
    seen = a["now"] - timedelta(seconds=20)
    await a["db"].execute(
        text("""INSERT INTO collector_health(collector,boot_id,seq,last_seen)
        VALUES('main',gen_random_uuid(),1,:seen)"""),
        dict(seen=seen),
    )
    await a["db"].commit()
    got = await a["sources"](a["viewer"])
    assert got["syslog"]["state"] == "listening" and got["trap"]["state"] == "not_configured"
    assert got["syslog"]["last_event"] is None and got["syslog"]["bindings"] == 1
    assert datetime.fromisoformat(got["_"]["collector_seen"]) == seen
    assert got["syslog"] | dict(state=0, bindings=0) == dict(
        source="syslog", state=0, bindings=0, last_event=None, events_today=0,
        events_yesterday=0, dropped_24h=0, storage_bytes=0,
        storage_limit=2147483648, retention_days=30,
    )  # fmt: skip

    at = a["now"] - timedelta(minutes=3)
    await a["db"].execute(
        text("""INSERT INTO telemetry_events
        (received_at,id,tenant_id,device_id,source,match,binding_id,binding_revision,message,
         source_address,collector)
        VALUES(:at,gen_random_uuid(),:tenant,:device,'syslog','bound',gen_random_uuid(),1,'fixture',
         '192.0.2.21','main')"""),
        dict(a, at=at),
    )
    for day, rows, size in ((at.date(), 7, 700), (at.date() - timedelta(days=1), 5, 500)):
        await a["db"].execute(
            text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
            VALUES(:tenant,'syslog',:day,:rows,:size)"""),
            dict(a, day=day, rows=rows, size=size),
        )
    gap = text("""INSERT INTO ingest_gaps(kind,tenant_id,stream,started_at,ended_at,dropped_samples,reason)
        VALUES(:kind,:tenant,:stream,:start,:start,:n,:reason)""")
    for kind, stream, age, n, reason in (
        ("collector_drop", "syslog", 1, 12, "rate_limit"),
        ("agent_drop", "syslog", 2, 3, "overflow"),
        ("collector_drop", "trap", 2, 9, "overload"),
        ("collector_drop", "syslog", 30, 99, "overload"),
        ("publish_failure", "metrics", 1, 50, "unrelated"),
    ):
        await a["db"].execute(
            gap, dict(a, kind=kind, stream=stream, start=a["now"] - timedelta(hours=age), n=n, reason=reason)
        )  # fmt: skip
    await a["db"].commit()
    got = await a["sources"]()
    s = got["syslog"]
    assert s["state"] == "receiving" and datetime.fromisoformat(s["last_event"]) == at
    assert (s["events_today"], s["events_yesterday"], s["storage_bytes"]) == (7, 5, 1200)
    assert s["dropped_24h"] == 15 and got["trap"]["dropped_24h"] == 9
    assert [(g["source"], g["dropped"], g["reason"]) for g in got["_"]["gaps"]] == [
        ("syslog", 12, "rate_limit"),
        ("syslog", 3, "overflow"),
        ("trap", 9, "overload"),
    ]
    # Another organization sees none of it and cannot ask for this one.
    theirs = await a["sources"](a["other"], a["other"]["tenant_id"])
    assert theirs["syslog"]["state"] == "not_configured" and not theirs["_"]["gaps"]
    assert theirs["syslog"]["storage_bytes"] == 0
    assert (await a["sources"](a["other"])).status_code == 403


async def test_disabled_collector_reports_nothing_configured(api, monkeypatch):
    await api["bind"]()
    monkeypatch.setattr(settings, "TOD_COLLECTOR", False)
    got = await api["sources"]()
    assert got["syslog"]["state"] == "not_configured" and got["_"]["collector_enabled"] is False


async def test_retention_change_is_audited_and_confirms_deletion(api):
    a = api
    put = lambda who, source, **body: a["client"].put(  # noqa: E731
        f"{a['base']}/retention/{source}", json=body, headers=who["headers"]
    )
    assert (await put(a["viewer"], "syslog", days=7)).status_code == 403
    assert (await put(a["other"], "syslog", days=7)).status_code == 403
    # Flows have their own period. A source that stores nothing has none.
    assert (await put(a["owner"], "link", days=7)).status_code == 422
    assert (await put(a["owner"], "syslog", days=0)).status_code == 422
    assert (await put(a["owner"], "syslog", days=91)).status_code == 422

    old = a["now"].date() - timedelta(days=20)
    await a["db"].execute(
        text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
        VALUES(:tenant,'syslog',:day,40,4000)"""),
        dict(a, day=old),
    )
    await a["db"].commit()
    # Longer keeps everything and needs no confirmation.
    assert (await put(a["owner"], "syslog", days=60)).json() == dict(source="syslog", days=60)
    refused = await put(a["owner"], "syslog", days=7)
    assert refused.status_code == 409
    assert refused.json()["detail"] == dict(
        message="A shorter period deletes stored events. Confirm to continue.",
        rows=40,
        before=(a["now"].date() - timedelta(days=7)).isoformat(),
    )
    days = text("SELECT days FROM telemetry_retention WHERE tenant_id=:tenant AND source='syslog'")
    assert await a["db"].scalar(days, a) == 60
    assert (await put(a["owner"], "syslog", days=7, confirm=True)).status_code == 200
    await a["db"].rollback()
    assert await a["db"].scalar(days, a) == 7
    assert (await a["sources"]())["syslog"]["retention_days"] == 7
    logged = text("""SELECT count(*) FROM audit_logs WHERE tenant_id=:tenant
        AND action='telemetry_retention_changed' AND user_id=:user""")
    who = dict(a, user=a["owner"]["user_id"])
    assert await a["db"].scalar(logged, who) == 2
    # Check results are kept like logs: per organization, 1 to 90 days, and a change is audited.
    assert (await put(a["owner"], "check", days=7)).json() == dict(source="check", days=7)
    assert (await put(a["owner"], "check", days=91)).status_code == 422
    await a["db"].rollback()
    assert await a["db"].scalar(logged, who) == 3


async def test_unmatched_and_binding_are_for_super_admins(api, create_test_device):
    a = api
    await a["db"].execute(
        text("""INSERT INTO telemetry_unmatched(address,listener,reason,count,first_seen,last_seen)
        VALUES('192.0.2.77','syslog','unknown',4,:now,:now),('192.0.2.78','trap','unknown',1,:now,:now)"""),
        a,
    )
    await a["db"].commit()
    for who in (a["owner"], a["viewer"]):
        assert (
            await a["client"].get("/api/telemetry/unmatched", headers=who["headers"])
        ).status_code == 403
        assert (
            await a["client"].post("/api/telemetry/bindings", json={}, headers=who["headers"])
        ).status_code == 403  # fmt: skip
    root = a["root"]["headers"]
    listed = (await a["client"].get("/api/telemetry/unmatched", headers=root)).json()
    assert [(i["address"], i["listener"], i["reason"], i["count"]) for i in listed["items"]] == [
        ("192.0.2.77", "syslog", "unknown", 4),
        ("192.0.2.78", "trap", "unknown", 1),
    ]
    assert listed["bindings"] == []

    body = dict(
        tenant_id=a["tenant"], device_id=str(a["device"]), listener="syslog", address="192.0.2.77"
    )
    # The device must belong to the named organization.
    wrong = await a["client"].post(
        "/api/telemetry/bindings", json=dict(body, tenant_id=a["other"]["tenant_id"]), headers=root
    )
    assert wrong.status_code == 404
    for bad in (
        dict(address="192.0.2.0/24"),
        dict(listener="ipfix"),
        dict(listener="flow"),
        dict(address="0.0.0.0"),
    ):
        assert (
            await a["client"].post("/api/telemetry/bindings", json=dict(body, **bad), headers=root)
        ).status_code == 422
    made = await a["client"].post("/api/telemetry/bindings", json=body, headers=root)
    assert made.status_code == 201
    # It is settled now. Packets counted after that, as a change of assignment does, do not
    # offer it again. The same address on another listener is another sender.
    await a["db"].execute(
        text("""INSERT INTO telemetry_unmatched(address,listener,reason,count,first_seen,last_seen)
        VALUES('192.0.2.77','syslog','stale',2,:now,:now),('192.0.2.77','trap','stale',2,:now,:now)"""),
        a,
    )
    await a["db"].commit()
    listed = (await a["client"].get("/api/telemetry/unmatched", headers=root)).json()
    assert [(i["address"], i["listener"]) for i in listed["items"]] == [
        ("192.0.2.77", "trap"),
        ("192.0.2.78", "trap"),
    ]
    assert [b["address"] for b in listed["bindings"]] == ["192.0.2.77"]
    # Asked for one organization, the answer holds that one's assignments and no other's.
    for tenant, held in ((a["tenant"], 1), (a["other"]["tenant_id"], 0)):
        one = await a["client"].get(
            "/api/telemetry/unmatched", params=dict(tenant_id=tenant), headers=root
        )
        assert len(one.json()["bindings"]) == held
    await a["db"].rollback()
    stored = (
        await a["db"].execute(
            text("""SELECT tenant_id::text,device_id,collector,path,listener,protocol,host(v.address),
                enabled,created_by::text FROM telemetry_active_bindings v
                JOIN telemetry_bindings b USING (id,tenant_id,device_id,collector,path,listener,protocol,enabled)
                WHERE id=:id"""),
            dict(id=made.json()["id"]),
        )
    ).one()
    assert stored == (a["tenant"], a["device"], "main", "local", "syslog", "syslog", "192.0.2.77", True, a["root"]["user_id"])  # fmt: skip
    # The same sender cannot be claimed twice, by anyone.
    second = await create_test_device(a["db"], a["other"]["tenant_id"], ip_address="192.0.2.77")
    await a["db"].commit()
    again = await a["client"].post(
        "/api/telemetry/bindings",
        json=dict(body, tenant_id=a["other"]["tenant_id"], device_id=str(second.id)),
        headers=root,
    )
    assert again.status_code == 409
    listed = (await a["client"].get("/api/telemetry/unmatched", headers=root)).json()
    assert [(i["address"], i["listener"]) for i in listed["items"]] == [
        ("192.0.2.77", "trap"),
        ("192.0.2.78", "trap"),
    ]
    assert [(b["id"], b["address"], b["tenant_id"]) for b in listed["bindings"]] == [
        (made.json()["id"], "192.0.2.77", a["tenant"])
    ]
    assert (await a["sources"]())["syslog"]["state"] == "listening"

    gone = await a["client"].delete(f"/api/telemetry/bindings/{made.json()['id']}", headers=root)
    assert gone.status_code == 204
    assert (
        await a["client"].delete(f"/api/telemetry/bindings/{made.json()['id']}", headers=root)
    ).status_code == 404
    await a["db"].rollback()
    actions = (
        await a["db"].execute(
            text("""SELECT action FROM audit_logs WHERE tenant_id=:tenant AND user_id=:user
            AND action LIKE 'telemetry_binding%' ORDER BY created_at"""),
            dict(a, user=a["root"]["user_id"]),
        )
    ).scalars().all()  # fmt: skip
    assert actions == ["telemetry_binding_created", "telemetry_binding_removed"]


# What the collector refuses in an assignment. One such row would make it refuse every
# organization's assignments together, so none may be stored.
REFUSED = {
    "unspecified": ("0.0.0.0", "::", "::ffff:0.0.0.0"),
    "loopback": ("127.0.0.1", "127.255.255.254", "::1", "::ffff:127.0.0.1"),
    "link-local": ("169.254.10.10", "fe80::1", "febf::1", "::ffff:169.254.10.10"),
    "multicast": ("224.0.0.1", "239.255.255.250", "ff02::1", "::ffff:224.0.0.1"),
    "broadcast": ("255.255.255.255", "::ffff:255.255.255.255"),
    "zoned": ("fe80::1%eth0", "2001:db8::80%eth0"),
}


async def test_binding_refuses_every_address_the_collector_refuses(api):
    a = api
    root = a["root"]["headers"]
    body = dict(tenant_id=a["tenant"], device_id=str(a["device"]), listener="syslog")

    async def stored():
        await a["db"].rollback()
        return await a["db"].scalar(
            text("""SELECT (SELECT count(*) FROM telemetry_bindings)
                +(SELECT count(*) FROM audit_logs WHERE action='telemetry_binding_created')""")
        )

    before, accepted = await stored(), []
    for kind, addresses in REFUSED.items():
        for address in addresses:
            for listener in ("syslog", "netflow"):
                r = await a["client"].post(
                    "/api/telemetry/bindings",
                    json=dict(body, listener=listener, address=address),
                    headers=root,
                )
                if r.status_code != 422 or "cannot be assigned" not in r.text:
                    accepted.append((kind, address, listener, r.status_code))
                if r.status_code == 201:
                    await a["client"].delete(
                        f"/api/telemetry/bindings/{r.json()['id']}", headers=root
                    )
    assert accepted == []
    assert await stored() == before

    # Ordinary senders still bind, on either family and as an IPv4-mapped address.
    for address in ("192.0.2.80", "2001:db8::80", "::ffff:192.0.2.81"):
        made = await a["client"].post(
            "/api/telemetry/bindings", json=dict(body, address=address), headers=root
        )
        assert made.status_code == 201, (address, made.text)
        await a["db"].rollback()
        assert (
            await a["db"].scalar(
                text("SELECT host(address) FROM telemetry_active_bindings WHERE id=:id"),
                dict(id=made.json()["id"]),
            )
            == address
        )
        gone = await a["client"].delete(
            f"/api/telemetry/bindings/{made.json()['id']}", headers=root
        )
        assert gone.status_code == 204


async def test_loss_is_listed_for_the_exporter_asked_about(api, create_test_device):
    a = api
    db = a["db"]
    second = await create_test_device(db, a["tenant"], ip_address="192.0.2.22")
    theirs = await create_test_device(db, a["other"]["tenant_id"], ip_address="192.0.2.21")
    await db.commit()
    first, other = a["device"], a["other"]["tenant_id"]
    gap = text("""INSERT INTO ingest_gaps
        (kind,tenant_id,device_id,stream,started_at,ended_at,dropped_samples,reason)
        VALUES(:kind,:tenant,:device,:stream,:start,:start,:n,:reason)""")
    for tenant, device, kind, stream, age, n, reason in (
        (a["tenant"], first, "collector_drop", "flow", 1, 5, "rate_limit"),
        (a["tenant"], second.id, "collector_drop", "flow", 2, 7, "overload"),
        (a["tenant"], None, "storage_limit", "flow", 3, 11, "Storage limit reached"),
        (a["tenant"], first, "consumer_drop", "syslog", 4, 2, "stale"),
        # Dropped after its assignment stopped being current: nobody can say whose it was.
        (a["tenant"], None, "collector_drop", "flow", 5, 4, "rate_limit"),
        (other, theirs.id, "collector_drop", "flow", 1, 13, "rate_limit"),
        (other, None, "storage_limit", "flow", 3, 17, "Storage limit reached"),
    ):
        row = dict(tenant=tenant, device=device, kind=kind, stream=stream, n=n, reason=reason)
        await db.execute(gap, dict(row, start=a["now"] - timedelta(hours=age)))
    await db.commit()

    async def loss(who=a["owner"], tenant=a["tenant"], **params):
        r = await a["client"].get(
            f"/api/tenants/{tenant}/telemetry/sources", headers=who["headers"], params=params
        )
        assert r.status_code == 200, r.text
        got = r.json()
        flow = next(i for i in got["items"] if i["source"] == "flow")
        return flow["dropped_24h"], [
            (g["source"], g["dropped"], g["scope"], g["device_id"]) for g in got["gaps"]
        ]

    mine, also = str(first), str(second.id)
    ours = [("flow", 11, "organization", None), ("flow", 4, "organization", None)]
    try:
        # One exporter: its own loss and the organization's, never another exporter's.
        assert await loss(device_id=mine) == (
            20,
            [
                ("flow", 5, "exporter", mine),
                ("flow", 11, "organization", None),
                ("syslog", 2, "exporter", mine),
                ("flow", 4, "organization", None),
            ],
        )
        assert await loss(a["viewer"], device_id=also) == (
            22,
            [("flow", 7, "exporter", also), *ours],
        )
        # No exporter named: every loss of the organization, each marked with its owner.
        assert await loss() == (
            27,
            [
                ("flow", 5, "exporter", mine),
                ("flow", 7, "exporter", also),
                ("flow", 11, "organization", None),
                ("syslog", 2, "exporter", mine),
                ("flow", 4, "organization", None),
            ],
        )
        # Another organization's loss never appears, whichever device is named. Its device
        # gets the answer of a device that does not exist, so the ID reveals nothing.
        nobody = "00000000-0000-4000-8000-000000000001"
        assert await loss(device_id=str(theirs.id)) == await loss(device_id=nobody) == (15, ours)
        assert await loss(a["other"], other, device_id=mine) == (
            17,
            [("flow", 17, "organization", None)],
        )
        assert await loss(a["other"], other, device_id=str(theirs.id)) == (
            30,
            [("flow", 13, "exporter", str(theirs.id)), ("flow", 17, "organization", None)],
        )
        r = await a["client"].get(
            a["base"] + "/sources", headers=a["owner"]["headers"], params=dict(device_id="first")
        )
        assert r.status_code == 422
    finally:
        await db.rollback()
        await db.execute(text("DELETE FROM ingest_gaps WHERE tenant_id=:other"), dict(other=other))
        await db.commit()


async def test_flow_senders_health_and_retention(api):
    a = api
    root = a["root"]["headers"]
    body = dict(tenant_id=a["tenant"], device_id=str(a["device"]), address="192.0.2.77")
    made = []
    # A flow sender keeps every rule of the route: super admins only, and only their own device.
    for who in (a["owner"], a["viewer"]):
        refused = await a["client"].post(
            "/api/telemetry/bindings", json=dict(body, listener="netflow"), headers=who["headers"]
        )
        assert refused.status_code == 403
    wrong = await a["client"].post(
        "/api/telemetry/bindings",
        json=dict(body, listener="netflow", tenant_id=a["other"]["tenant_id"]),
        headers=root,
    )
    assert wrong.status_code == 404
    # One sender may export NetFlow or IPFIX on one listener and sFlow on the other.
    for listener in ("netflow", "sflow"):
        r = await a["client"].post(
            "/api/telemetry/bindings", json=dict(body, listener=listener), headers=root
        )
        assert r.status_code == 201, r.text
        made.append(r.json()["id"])
    again = await a["client"].post(
        "/api/telemetry/bindings", json=dict(body, listener="netflow"), headers=root
    )
    assert again.status_code == 409
    await a["db"].rollback()
    stored = await a["db"].execute(
        text("""SELECT listener,protocol,path FROM telemetry_active_bindings
            WHERE id=ANY(:ids) ORDER BY listener"""),
        dict(ids=made),
    )
    assert [tuple(r) for r in stored.all()] == [
        ("netflow", "flow", "local"),
        ("sflow", "flow", "local"),
    ]
    audited = await a["db"].execute(
        text("""SELECT resource_id,device_id FROM audit_logs WHERE tenant_id=:tenant
            AND user_id=:user AND action='telemetry_binding_created' AND resource_id=ANY(:ids)"""),
        dict(a, user=a["root"]["user_id"], ids=made),
    )
    # The details are encrypted at rest, so the row is matched by the assignment it names.
    assert sorted(tuple(r) for r in audited.all()) == sorted((i, a["device"]) for i in made)
    got = await a["sources"]()
    assert got["flow"]["state"] == "listening" and got["flow"]["bindings"] == 2
    assert got["syslog"]["state"] == "not_configured"

    heard = a["now"].replace(second=0, microsecond=0) - timedelta(minutes=4)
    await a["db"].execute(
        text("""INSERT INTO flow_exporters(tenant_id,device_id,minute,version,last_seen)
            VALUES(:tenant,:device,:heard,'ipfix',:heard)"""),
        dict(a, heard=heard),
    )
    await a["db"].execute(
        text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
            VALUES(:tenant,'flow',:day,40,7400)"""),
        dict(a, day=a["now"].date()),
    )
    await a["db"].execute(
        text("""INSERT INTO ingest_gaps(kind,tenant_id,stream,started_at,ended_at,dropped_samples,reason)
            VALUES('collector_drop',:tenant,'flow',:start,:start,6,'key_share')"""),
        dict(a, start=a["now"] - timedelta(hours=1)),
    )
    await a["db"].commit()
    got = await a["sources"](a["viewer"])
    f = got["flow"]
    assert f["state"] == "receiving" and datetime.fromisoformat(f["last_event"]) == heard
    assert (f["events_today"], f["storage_bytes"], f["dropped_24h"]) == (40, 7400, 6)
    assert [(g["source"], g["dropped"], g["reason"]) for g in got["_"]["gaps"]] == [
        ("flow", 6, "key_share")
    ]
    # Flow retention is its own setting.
    r = await a["client"].put(
        a["base"] + "/retention/flow", json=dict(days=7), headers=a["owner"]["headers"]
    )
    assert r.status_code == 200, r.text
    got = await a["sources"]()
    assert got["flow"]["retention_days"] == 7 and got["syslog"]["retention_days"] == 30
    await a["db"].execute(text("DELETE FROM flow_exporters WHERE tenant_id=:tenant"), a)
    await a["db"].execute(text("DELETE FROM telemetry_bindings WHERE tenant_id=:tenant"), a)
    await a["db"].commit()
