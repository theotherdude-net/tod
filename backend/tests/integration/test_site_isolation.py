"""One organization, one device address at two sites: each sender's rows stay on its device.

The first site's device is reached through an agent and the second through the tunnel.
Both have the address 198.51.100.2, so only the assignment says whose a row is.
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.routers import flows as flow_routes
from app.routers import telemetry
from app.services import flows, telemetry_events
from app.services.telemetry_consumer import process

from .test_check_alerts import watch  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ADDRESS = "198.51.100.2"
GAPS = text("""SELECT device_id,stream,dropped_samples,reason FROM ingest_gaps
    WHERE kind='consumer_drop' AND tenant_id=:t ORDER BY stream,dropped_samples""")
MINUTE = (datetime.now(UTC) - timedelta(minutes=5)).replace(second=0, microsecond=0)


@pytest_asyncio.fixture
async def sites(
    test_app, client, admin_session, service_engine, auth_headers_factory, create_test_device
):
    for router in (telemetry.logs, flow_routes.router):
        test_app.include_router(router, prefix="/api")
    db = admin_session
    owner = await auth_headers_factory(db, role="tenant_admin")
    tenant = owner["tenant_id"]
    place = {}
    for path in ("agent", "vpn"):
        site = await db.scalar(
            text("INSERT INTO sites(tenant_id,name) VALUES(:t,:name) RETURNING id"),
            dict(t=tenant, name=f"site by {path}"),
        )
        device = await create_test_device(db, tenant, ip_address=ADDRESS)
        await db.execute(
            text("UPDATE devices SET site_id=:s WHERE id=:d"), dict(s=site, d=device.id)
        )
        place[path] = dict(path=path, site=site, device=device.id, binding={})
    agent = await db.scalar(
        text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,targets,digest,
                inventory_site_id)
            VALUES(:t,'fixture',60,jsonb_build_object(CAST(:d AS text),CAST(:a AS text)),:digest,:s)
            RETURNING id"""),
        dict(
            t=tenant,
            d=str(place["agent"]["device"]),
            a=ADDRESS,
            digest=uuid4().hex * 2,
            s=place["agent"]["site"],
        ),
    )
    key = uuid4().hex
    await db.execute(
        text("""INSERT INTO vpn_config(tenant_id,server_private_key,server_public_key,
                subnet_index,subnet,server_address,is_enabled)
            VALUES(:t,''::bytea,:key,1,'198.51.100.0/24','198.51.100.1/24',true)"""),
        dict(t=tenant, key=key),
    )
    await db.execute(
        text("""INSERT INTO vpn_peers(id,tenant_id,device_id,peer_private_key,peer_public_key,
                assigned_ip)
            VALUES(gen_random_uuid(),:t,:d,''::bytea,:key,:a)"""),
        dict(t=tenant, d=place["vpn"]["device"], key=key, a=ADDRESS + "/24"),
    )
    for protocol, listener in (("syslog", "syslog"), ("trap", "trap"), ("flow", "netflow")):
        for path, p in place.items():
            p["binding"][protocol] = await db.scalar(
                text("""INSERT INTO telemetry_bindings
                    (tenant_id,site_id,device_id,collector,path,listener,protocol,address,enabled)
                    VALUES(:t,:s,:d,'main',:path,:listener,:protocol,CAST(:a AS inet),true)
                    RETURNING id"""),
                dict(
                    t=tenant,
                    s=p["site"],
                    d=p["device"],
                    path=path,
                    listener=str(agent) if path == "agent" else listener,
                    protocol=protocol,
                    a=ADDRESS,
                ),
            )
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='consumer_drop'"))
    await db.commit()
    factory = async_sessionmaker(service_engine, expire_on_commit=False)

    def events(source, p, said=None, text_=None):
        """A batch of two events on one assignment. `said` is what the records claim."""
        said = said or p
        rows = [
            dict(
                id=str(uuid4()),
                tenant_id=tenant,
                binding_id=str(p["binding"][source]),
                binding_revision=1,
                site_id=str(said["site"]),
                device_id=str(said["device"]),
                source=source,
                source_address=ADDRESS,
                match=said["path"],
                received_at=(MINUTE + timedelta(seconds=i)).isoformat(),
                body=dict(message=text_ or f"{source} line {i} by {p['path']}"),
            )
            for i in range(2)
        ]
        return _message(f"telemetry.events.main.{tenant}.{p['binding'][source]}", rows)

    def minute(p, said=None, bytes_=1000):
        said = said or p
        body = dict(
            id=str(uuid4()),
            seq=0,
            tenant_id=tenant,
            binding_id=str(p["binding"]["flow"]),
            binding_revision=1,
            site_id=str(said["site"]),
            device_id=str(said["device"]),
            minute=MINUTE.isoformat(),
            rows=[
                dict(in_if=1, out_if=2, src="203.0.113.7", dst="203.0.113.9", proto=6,
                     service_port=443, bytes=bytes_, packets=10)
            ],
            exporter=None,
        )  # fmt: skip
        return _message(f"telemetry.flows.main.{tenant}.{p['binding']['flow']}", body)

    async def deliver(write, *messages):
        await process(list(messages), factory, write)

    async def get(path, **params):
        reply = await client.get(
            f"/api/tenants/{tenant}{path}", headers=owner["headers"], params=params
        )
        assert reply.status_code == 200, reply.text
        return reply.json()["items"]

    yield SimpleNamespace(
        db=db, tenant=tenant, events=events, minute=minute, deliver=deliver, get=get, **place
    )
    await db.rollback()
    for table in ("telemetry_events", "flow_minutes", "telemetry_usage", "audit_logs"):
        await db.execute(text(f"DELETE FROM {table} WHERE tenant_id=:t"), dict(t=tenant))
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='consumer_drop'"))
    await db.commit()


def _message(subject, body):
    return SimpleNamespace(
        subject=subject,
        data=json.dumps(body).encode(),
        metadata=SimpleNamespace(num_delivered=1),
        ack=AsyncMock(),
        nak=AsyncMock(),
    )


async def test_events_two_sites_isolation(sites):
    s = sites
    assert (
        await s.db.scalar(
            text("SELECT count(*) FROM telemetry_active_bindings WHERE tenant_id=:t"),
            dict(t=s.tenant),
        )
        == 6
    )
    for source in ("syslog", "trap"):
        await s.deliver(telemetry_events.write, s.events(source, s.agent), s.events(source, s.vpn))
        # The same address, claimed for the other site's device, is not relabeled to fit.
        for p, said in ((s.agent, s.vpn), (s.vpn, s.agent)):
            crossed = s.events(source, p, said, text_="crossed")
            await s.deliver(telemetry_events.write, crossed)
            crossed.ack.assert_awaited_once()
    stored = await s.db.execute(
        text("""SELECT site_id,device_id,match,source,host(source_address),count(*)
            FROM telemetry_events WHERE tenant_id=:t GROUP BY 1,2,3,4,5"""),
        dict(t=s.tenant),
    )
    assert sorted(map(tuple, stored), key=str) == sorted(
        [
            (p["site"], p["device"], p["path"], source, ADDRESS, 2)
            for p in (s.agent, s.vpn)
            for source in ("syslog", "trap")
        ],
        key=str,
    )
    # What was refused is counted against the assignment it arrived on.
    gaps = (await s.db.execute(GAPS, dict(t=s.tenant))).all()
    assert sorted(map(tuple, gaps), key=str) == sorted(
        [
            (p["device"], source, 2, "stale")
            for p in (s.agent, s.vpn)
            for source in ("syslog", "trap")
        ],
        key=str,
    )

    # Reading by site or by device finds one sender's lines, though every line has one address.
    for p in (s.agent, s.vpn):
        wanted = sorted(
            f"{source} line {i} by {p['path']}" for source in ("syslog", "trap") for i in range(2)
        )
        for by in (dict(site_id=str(p["site"])), dict(device_id=str(p["device"]))):
            found = await s.get("/telemetry/events", **by)
            assert sorted(i["message"] for i in found) == wanted, by
            assert {(i["site_id"], i["device_id"], i["source_address"]) for i in found} == {
                (str(p["site"]), str(p["device"]), ADDRESS)
            }
    assert len(await s.get("/telemetry/events")) == 8
    assert await s.get("/telemetry/events", text="crossed") == []


async def test_flows_two_sites_isolation(sites):
    s = sites
    await s.deliver(flows.write, s.minute(s.agent, bytes_=1000), s.minute(s.vpn, bytes_=77))
    for p, said in ((s.agent, s.vpn), (s.vpn, s.agent)):
        crossed = s.minute(p, said, bytes_=5_000_000)
        await s.deliver(flows.write, crossed)
        crossed.ack.assert_awaited_once()
    stored = await s.db.execute(
        text("SELECT site_id,device_id,binding_id,bytes FROM flow_minutes WHERE tenant_id=:t"),
        dict(t=s.tenant),
    )
    assert sorted(map(tuple, stored), key=str) == sorted(
        [
            (s.agent["site"], s.agent["device"], s.agent["binding"]["flow"], 1000),
            (s.vpn["site"], s.vpn["device"], s.vpn["binding"]["flow"], 77),
        ],
        key=str,
    )
    gaps = (await s.db.execute(GAPS, dict(t=s.tenant))).all()
    assert sorted(map(tuple, gaps), key=str) == sorted(
        [(p["device"], "flow", 1, "stale") for p in (s.agent, s.vpn)], key=str
    )
    # Each device's talkers are its own, for the same hosts in the same minute.
    for p, size in ((s.agent, 1000), (s.vpn, 77)):
        found = await s.get("/flows/top", device_id=str(p["device"]), by="source")
        assert [(i["src"], i["bytes"]) for i in found] == [("203.0.113.7", size)]


async def test_check_alerts_two_sites_isolation(watch, create_test_device):  # noqa: F811
    """A failing check opens its alert on the device it names, not on one that shares the target."""
    s, a = watch, watch["a"]
    db = s["db"]
    # The fixture's device is 192.0.2.31. A second site has a device on the same address.
    site = await db.scalar(
        text("INSERT INTO sites(tenant_id,name) VALUES(:t,'second site') RETURNING id"),
        dict(t=a["tenant"]),
    )
    twin = (await create_test_device(db, a["tenant"], ip_address="192.0.2.31")).id
    await db.execute(text("UPDATE devices SET site_id=:s WHERE id=:d"), dict(s=site, d=twin))
    for name, device, server in (("here", a["device"], True), ("there", twin, False)):
        a[name] = await db.scalar(
            text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents,device_id,
                    failing_after,min_vantages)
                VALUES(:t,:name,'ping','192.0.2.31',:server,:agents,:device,2,1) RETURNING id"""),
            dict(
                t=a["tenant"],
                name=name,
                server=server,
                agents=[] if server else [a["agent"]],
                device=device,
            ),
        )
    await db.commit()

    await s["said"]("a", "agent", "there", "fail", "fail")
    assert await s["alerts"]("a") == [(twin, f"check:{a['there']}", "firing", "warning")]
    await s["said"]("a", "server", "here", "fail", "fail")
    assert sorted(await s["alerts"]("a"), key=str) == sorted(
        [
            (twin, f"check:{a['there']}", "firing", "warning"),
            (a["device"], f"check:{a['here']}", "firing", "warning"),
        ],
        key=str,
    )
    # One recovers. The other device's alert stays open.
    await s["said"]("a", "agent", "there", "ok")
    states = {(row[0], row[2]) for row in await s["alerts"]("a")}
    assert states == {(twin, "resolved"), (a["device"], "firing")}
    assert await s["alerts"]("b") == []
