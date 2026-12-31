"""Deleting an organization removes its telemetry and leaves its neighbour's.

Both organizations have a device on the same address, send the same hosts and check the
same target, so nothing here can be told apart by an address.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.services.auth import create_access_token

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ADDRESS = "192.0.2.21"
# What each telemetry source stores for one organization.
SOURCES = (
    "telemetry_bindings",
    "telemetry_events",
    "telemetry_usage",
    "telemetry_retention",
    "flow_minutes",
    "flow_exporters",
    "checks",
    "check_results",
    "interface_health",
    "ingest_gaps",
)
OWNED = text("""SELECT c.table_name FROM information_schema.columns c
    JOIN information_schema.tables t USING(table_schema,table_name)
    WHERE c.table_schema='public' AND c.column_name='tenant_id' AND t.table_type='BASE TABLE'
    ORDER BY 1""")


async def _fill(db, create_test_tenant, create_test_device, listener):
    """One organization holding rows from every source, all about the shared address."""
    tenant = await create_test_tenant(db)
    device = await create_test_device(db, tenant.id, ip_address=ADDRESS)
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    p = dict(t=tenant.id, d=device.id, a=ADDRESS, at=now - timedelta(minutes=5), day=now.date())
    p["site"] = await db.scalar(
        text("INSERT INTO sites(tenant_id,name) VALUES(:t,'fixture site') RETURNING id"), p
    )
    p["agent"] = await db.scalar(
        text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,digest)
            VALUES(:t,'agent',60,:digest) RETURNING id"""),
        dict(p, digest=uuid4().hex * 2),
    )
    for protocol, name in (("flow", listener), ("syslog", "syslog"), ("trap", "trap")):
        # One listener never serves one address twice, so the flow listeners differ.
        await db.execute(
            text("""INSERT INTO telemetry_bindings
                (tenant_id,device_id,collector,path,listener,protocol,address,enabled)
                VALUES(:t,:d,'main','local',:listener,:protocol,CAST(:a AS inet),:on)"""),
            dict(p, listener=name, protocol=protocol, on=protocol == "flow"),
        )
    for source in ("syslog", "trap"):
        await db.execute(
            text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,
                    binding_id,binding_revision,message,source_address,collector)
                VALUES(:at,gen_random_uuid(),:t,:d,:source,'bound',gen_random_uuid(),1,
                    'line from the shared address',CAST(:a AS inet),'main')"""),
            dict(p, source=source),
        )
    await db.execute(
        text("""INSERT INTO flow_minutes(minute,batch_id,seq,tenant_id,device_id,binding_id,
                binding_revision,in_if,out_if,src,dst,proto,service_port,bytes,packets)
            VALUES(:at,gen_random_uuid(),0,:t,:d,gen_random_uuid(),1,1,2,'198.51.100.7',
                '203.0.113.1',6,443,1000,10)"""),
        p,
    )
    await db.execute(
        text("""INSERT INTO flow_exporters(tenant_id,device_id,minute,version,last_seen)
            VALUES(:t,:d,:at,'ipfix',:at)"""),
        p,
    )
    p["check"] = await db.scalar(
        text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents,device_id)
            VALUES(:t,'gateway','ping',:a,true,CAST(:agents AS uuid[]),:d) RETURNING id"""),
        dict(p, agents=[p["agent"]]),
    )
    for place in (None, p["agent"]):
        await db.execute(
            text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state)
                VALUES(:at,:t,:check,:place,'ok')"""),
            dict(p, place=place),
        )
    await db.execute(
        text("""INSERT INTO interface_health(time,tenant_id,device_id,interface,oper_up)
            VALUES(:at,:t,:d,'ether1',true)"""),
        p,
    )
    for source in ("syslog", "trap", "flow", "check"):
        await db.execute(
            text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
                VALUES(:t,:source,:day,1,100)"""),
            dict(p, source=source),
        )
        await db.execute(
            text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,:source,7)"),
            dict(p, source=source),
        )
    await db.execute(
        text("""INSERT INTO ingest_gaps(kind,poller_instance,tenant_id,device_id,stream,
                started_at,ended_at,dropped_samples,reason)
            VALUES('consumer_drop','main',:t,:d,'flow',:at,:at,3,'stale')"""),
        p,
    )
    return p


@pytest_asyncio.fixture
async def two(test_app, client, admin_session, create_test_tenant, create_test_device, create_test_user):  # fmt: skip
    db = admin_session
    gone = await _fill(db, create_test_tenant, create_test_device, "netflow")
    kept = await _fill(db, create_test_tenant, create_test_device, "sflow")
    admin = await create_test_user(db, None, role="super_admin")
    member = await create_test_user(db, gone["t"], role="tenant_admin")
    await db.commit()

    def session(user, tenant, role):
        return {"Authorization": "Bearer " + create_access_token(user.id, tenant, role)}

    async def held(tenant):
        """How many rows each table with an organization column holds for this one."""
        await db.rollback()
        tables = (await db.execute(OWNED)).scalars().all()
        return {
            table: await db.scalar(
                text(f'SELECT count(*) FROM "{table}" WHERE tenant_id=:t'), dict(t=tenant)
            )
            for table in tables
        }

    yield dict(
        client=client,
        gone=gone,
        kept=kept,
        held=held,
        admin=session(admin, None, "super_admin"),
        member=session(member, gone["t"], "tenant_admin"),
    )
    await db.rollback()
    for table in ("ingest_gaps", "interface_health"):
        await db.execute(
            text(f"DELETE FROM {table} WHERE tenant_id=ANY(:t)"), dict(t=[gone["t"], kept["t"]])
        )
    await db.commit()


async def test_organization_deletion_isolation(two):
    s = two
    before = {who: await s["held"](s[who]["t"]) for who in ("gone", "kept")}
    for who in ("gone", "kept"):
        # The fixture really did store something from every source for both.
        assert {t: before[who][t] for t in SOURCES} == dict(
            telemetry_bindings=3,
            telemetry_events=2,
            telemetry_usage=4,
            telemetry_retention=4,
            flow_minutes=1,
            flow_exporters=1,
            checks=1,
            check_results=2,
            interface_health=1,
            ingest_gaps=1,
        ), who

    # Only a super admin deletes an organization.
    path = f"/api/tenants/{s['gone']['t']}"
    assert (await s["client"].delete(path, headers=s["member"])).status_code == 403
    assert await s["held"](s["gone"]["t"]) == before["gone"]
    reply = await s["client"].delete(path, headers=s["admin"])
    assert reply.status_code == 204, reply.text

    # The neighbour on the same address keeps every row it had, in every table.
    assert await s["held"](s["kept"]["t"]) == before["kept"]
    left = await s["held"](s["gone"]["t"])
    assert {table: n for table, n in left.items() if n} == {}
