"""Deleting an organization removes the measurements kept about its devices.

`test_organization_deletion.py` covers what version 10 stores. This file covers the tables
that hold an organization's id without a key to the organization: the measurement
history, the traffic summaries and the record of lost data.
"""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.services.auth import create_access_token

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ADDRESS = "192.0.2.22"
# One row for one organization in each table. :t organization, :d device, :at a recent time.
# :bucket is a summary window a day earlier: a reading that arrives invalidates its own window.
ROWS = {
    "interface_metrics": """INSERT INTO interface_metrics(time,device_id,tenant_id,interface,rx_bytes)
        VALUES(:at,:d,:t,'ether1',1)""",
    "health_metrics": """INSERT INTO health_metrics(time,device_id,tenant_id,cpu_load)
        VALUES(:at,:d,:t,1)""",
    "wireless_metrics": """INSERT INTO wireless_metrics(time,device_id,tenant_id,interface,client_count)
        VALUES(:at,:d,:t,'wlan1',1)""",
    "wireless_registrations": """INSERT INTO wireless_registrations
        (time,device_id,tenant_id,interface,mac_address) VALUES(:at,:d,:t,'wlan1','00:00:5E:00:53:01')""",
    "rf_monitor_stats": """INSERT INTO rf_monitor_stats(time,device_id,tenant_id,interface,noise_floor)
        VALUES(:at,:d,:t,'wlan1',-100)""",
    "snmp_metrics": """INSERT INTO snmp_metrics(time,device_id,tenant_id,metric_name,metric_group,oid)
        VALUES(:at,:d,:t,'sysUpTime','system','1.3.6.1.2.1.1.3.0')""",
    "interface_rollups": """INSERT INTO interface_rollups(bucket,tenant_id,device_id,interface,t0,t1)
        VALUES(:bucket,:t,:d,'ether1',:at,:at)""",
    "ingest_gaps": """INSERT INTO ingest_gaps(kind,poller_instance,tenant_id,device_id,stream,
        started_at,ended_at,dropped_samples,reason)
        VALUES('publish_failure','main',:t,:d,'metrics',:at,:at,3,'fixture')""",
}
# Every base table that holds an organization id and has no key that removes its rows with
# the organization, or with something the organization owns.
UNKEYED = text("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    JOIN pg_attribute a ON a.attrelid=c.oid AND a.attname='tenant_id' AND NOT a.attisdropped
    WHERE n.nspname='public' AND c.relkind IN ('r','p') AND NOT EXISTS (
        SELECT 1 FROM pg_constraint k WHERE k.conrelid=c.oid AND k.contype='f'
            AND k.confdeltype='c' AND a.attnum=ANY(k.conkey))
    ORDER BY 1""")


@pytest_asyncio.fixture
async def two(client, admin_session, create_test_tenant, create_test_device, create_test_user):
    db = admin_session
    at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    bucket = at.replace(minute=0, second=0) - timedelta(days=1)
    await db.execute(
        text("INSERT INTO traffic_windows(bucket) VALUES(:b) ON CONFLICT DO NOTHING"),
        dict(b=bucket),
    )
    found = {}
    for who in ("gone", "kept"):
        tenant = await create_test_tenant(db)
        device = await create_test_device(db, tenant.id, ip_address=ADDRESS)
        found[who] = tenant.id
        for statement in ROWS.values():
            await db.execute(text(statement), dict(t=tenant.id, d=device.id, at=at, bucket=bucket))
    admin = await create_test_user(db, None, role="super_admin")
    token = create_access_token(admin.id, None, "super_admin")
    await db.commit()

    async def held(tenant):
        await db.rollback()
        return {
            table: await db.scalar(
                text(f'SELECT count(*) FROM "{table}" WHERE tenant_id=:t'), dict(t=tenant)
            )
            for table in ROWS
        }

    yield dict(found, client=client, held=held, admin={"Authorization": "Bearer " + token})
    await db.rollback()
    for table in ROWS:
        await db.execute(
            text(f'DELETE FROM "{table}" WHERE tenant_id=ANY(:t)'),
            dict(t=[found["gone"], found["kept"]]),
        )
    await db.commit()


async def test_measurements_go_with_the_organization_and_the_neighbour_keeps_its_own(two):
    s = two
    one_each = dict.fromkeys(ROWS, 1)
    assert await s["held"](s["gone"]) == one_each and await s["held"](s["kept"]) == one_each

    reply = await s["client"].delete(f"/api/tenants/{s['gone']}", headers=s["admin"])
    assert reply.status_code == 204, reply.text

    assert {table: n for table, n in (await s["held"](s["gone"])).items() if n} == {}
    assert await s["held"](s["kept"]) == one_each


async def test_measurements_go_with_a_deleted_device_and_its_neighbour_keeps_its_own(
    two, admin_session, create_test_device
):
    s, db = two, admin_session
    at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    bucket = at.replace(minute=0, second=0) - timedelta(days=1)
    # A second device in the organization that stays, with a row in every table.
    other = (await create_test_device(db, s["kept"], ip_address="192.0.2.23")).id
    for statement in ROWS.values():
        await db.execute(text(statement), dict(t=s["kept"], d=other, at=at, bucket=bucket))
    await db.commit()
    assert await s["held"](s["kept"]) == dict.fromkeys(ROWS, 2)

    reply = await s["client"].delete(
        f"/api/tenants/{s['kept']}/devices/{other}", headers=s["admin"]
    )
    assert reply.status_code == 204, reply.text

    left = {
        table: await db.scalar(
            text(f'SELECT count(*) FROM "{table}" WHERE device_id=:d'), dict(d=other)
        )
        for table in ROWS
    }
    assert {table: n for table, n in left.items() if n} == {}
    # The organization's other device, and the other organization, keep what they had.
    assert await s["held"](s["kept"]) == dict.fromkeys(ROWS, 1)
    assert await s["held"](s["gone"]) == dict.fromkeys(ROWS, 1)


async def test_deleting_a_device_keeps_everybody_elses_traffic_summaries(
    two, admin_session, create_test_device
):
    """A traffic window is thrown away and rebuilt when a reading inside it changes. Readings
    that go with their device must not do that to the devices that remain."""
    s, db = two, admin_session
    at = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(hours=2)
    window = at.replace(minute=at.minute - at.minute % 15)
    stays = await db.scalar(text("SELECT id FROM devices WHERE tenant_id=:t"), dict(t=s["kept"]))
    goes = (await create_test_device(db, s["kept"], ip_address="192.0.2.24")).id
    reading = text("""INSERT INTO interface_metrics(time,device_id,tenant_id,interface,rx_bytes)
        VALUES(:at,:d,:t,'ether9',1)""")
    for device in (stays, goes):
        await db.execute(reading, dict(at=at, d=device, t=s["kept"]))
    # The window is summarized after both readings arrived.
    await db.execute(text("INSERT INTO traffic_windows(bucket) VALUES(:b)"), dict(b=window))
    await db.execute(
        text(ROWS["interface_rollups"]), dict(bucket=window, t=s["kept"], d=stays, at=at)
    )
    await db.commit()

    async def summarized():
        await db.rollback()
        return await db.scalar(
            text("SELECT count(*) FROM interface_rollups WHERE bucket=:b AND device_id=:d"),
            dict(b=window, d=stays),
        )

    reply = await s["client"].delete(f"/api/tenants/{s['kept']}/devices/{goes}", headers=s["admin"])
    assert reply.status_code == 204, reply.text
    assert await summarized() == 1
    # A reading of a device that still exists changing does rebuild the window, as before.
    await db.execute(
        text("DELETE FROM interface_metrics WHERE device_id=:d AND time=:at"),
        dict(d=stays, at=at),
    )
    await db.commit()
    assert await summarized() == 0


async def test_no_role_may_delete_the_history_directly(admin_session):
    """History goes with its device or organization, by the database. No role that the
    application uses holds a right to delete it, beyond the summaries the service rebuilds."""
    rows = await admin_session.execute(
        text("""SELECT r.rolname, c.relname FROM pg_roles r, pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relname=ANY(:tables) AND NOT r.rolsuper
              AND left(r.rolname,3)<>'pg_' AND r.oid<>c.relowner
              AND has_table_privilege(r.oid, c.oid, 'DELETE')"""),
        dict(tables=list(ROWS)),
    )
    assert {tuple(row) for row in rows} == {("tod_service", "interface_rollups")}


async def test_every_table_without_a_key_to_the_organization_is_covered_here(admin_session):
    """A new table that holds an organization id must either be removed by the database
    with the organization, or be added to the deletion and to ROWS above."""
    unkeyed = set((await admin_session.execute(UNKEYED)).scalars())
    assert unkeyed == set(ROWS)
