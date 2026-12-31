"""The metrics report as the app role runs it: right sums, one organization, one read of the samples."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.database import set_tenant_context
from app.services.report_service import _metrics_summary

pytestmark = pytest.mark.integration
NOW = datetime.now(UTC).replace(microsecond=0)


async def _samples(db, tenant, device, *cpu):
    for n, value in enumerate(cpu):
        await db.execute(
            text("""INSERT INTO health_metrics(time,device_id,tenant_id,cpu_load,free_memory,total_memory)
                VALUES(:at,:d,:t,:cpu,25,100)"""),
            dict(at=NOW - timedelta(minutes=n + 1), d=device, t=tenant, cpu=value),
        )


@pytest.mark.asyncio
async def test_metrics_report(admin_session, app_session, create_test_tenant, create_test_device):
    db = admin_session
    mine, other = await create_test_tenant(db), await create_test_tenant(db)
    router = await create_test_device(db, mine.id, hostname="router")
    idle = await create_test_device(db, mine.id, hostname="idle", ip_address="192.0.2.9")
    remote = await create_test_device(db, mine.id, hostname="remote", ip_address="192.0.2.10")
    theirs = await create_test_device(db, other.id, hostname="theirs", ip_address="192.0.2.11")
    await _samples(db, mine.id, router.id, 10, 30)
    await _samples(db, mine.id, idle.id, 2)
    await _samples(db, other.id, theirs.id, 90)
    # A device a remote poller reads has samples only on its remote interface, two in one poll.
    for name in ("Remote ab12 · ether1", "Remote ab12 · ether2", "UniFi uplink"):
        await db.execute(
            text("""INSERT INTO interface_metrics(time,device_id,tenant_id,interface,rx_bytes,tx_bytes)
                VALUES(:at,:d,:t,:i,1,1)"""),
            dict(at=NOW - timedelta(minutes=1), d=remote.id, t=mine.id, i=name),
        )
    # An ordinary interface of a router is not a source of its own.
    await db.execute(
        text("""INSERT INTO interface_metrics(time,device_id,tenant_id,interface,rx_bytes,tx_bytes)
            VALUES(:at,:d,:t,'ether1',1,1)"""),
        dict(at=NOW - timedelta(minutes=1), d=idle.id, t=mine.id),
    )
    await db.commit()

    await set_tenant_context(app_session, str(mine.id))
    found = await _metrics_summary(app_session, mine.id, NOW - timedelta(hours=1), NOW)
    assert [
        (d["hostname"], d["avg_cpu"], d["peak_cpu"], d["avg_mem"], d["data_points"], d["source"])
        for d in found["devices"]
    ] == [
        ("router", 20.0, 30.0, 75.0, 2, "Device health"),
        ("idle", 2.0, 2.0, 75.0, 1, "Device health"),
        ("remote", None, None, None, 1, "SNMP"),
    ]
