"""Exercise the health repository as the API service, on a disposable database."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app.services.collector_health import decode, receive, watch

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2026, 1, 1, tzinfo=UTC)
BOOT = uuid4()
MINUTE = timedelta(minutes=1)


def report(**kw):
    return decode(
        json.dumps(
            dict({"boot_id": str(BOOT), "started": NOW.isoformat(), "seq": 1}, **kw)
        ).encode()
    )


async def test_duplicate_health_reports(
    admin_session, service_engine, create_test_tenant, create_test_device, app_session_factory
):
    db = admin_session
    tenant = await create_test_tenant(db)
    other = await create_test_tenant(db)
    device = await create_test_device(db, tenant.id, ip_address="192.0.2.1")
    key = uuid4()
    await db.execute(
        text("""INSERT INTO telemetry_bindings
        (id,tenant_id,device_id,collector,path,listener,protocol,address,enabled)
        VALUES (:key,:owner,:device,'main','local','syslog','syslog','192.0.2.1',true)"""),
        dict(key=key, owner=tenant.id, device=device.id),
    )
    await db.commit()
    drop = dict(binding_id=str(key), revision=1, source="syslog", reason="overload", count=12)
    item = dict(listener="trap", address="192.0.2.7", reason="unknown", count=2)
    first = report(drops=[drop], unmatched=[item])
    results = await asyncio.gather(*(receive(service_engine, first, NOW) for _ in range(2)))
    assert sorted(results) == [False, True]
    assert (
        await db.execute(
            text("""SELECT tenant_id,device_id,stream,dropped_samples
          FROM ingest_gaps WHERE kind='collector_drop'""")
        )
    ).one() == (tenant.id, device.id, "syslog", 12)
    async with app_session_factory(str(other.id)) as scoped:
        assert not await scoped.scalar(
            text("SELECT count(*) FROM ingest_gaps WHERE kind='collector_drop'")
        )
    assert await db.scalar(text("SELECT count FROM telemetry_unmatched")) == 2
    await db.execute(text("UPDATE telemetry_bindings SET revision=2 WHERE id=:key"), dict(key=key))
    await db.commit()
    await receive(service_engine, report(seq=2, drops=[drop]), NOW + MINUTE)
    assert not await receive(service_engine, first, NOW + 2 * MINUTE)
    assert (
        await db.scalar(
            text("SELECT count(*) FROM ingest_gaps WHERE tenant_id=:id"), {"id": tenant.id}
        )
        == 1
    )
    assert (
        await db.scalar(
            text(
                "SELECT dropped_samples FROM ingest_gaps WHERE kind='collector_drop' AND tenant_id IS NULL"
            )
        )
        == 12
    )
    assert not await db.scalar(
        text("SELECT has_table_privilege('tod_service','ingest_gaps','INSERT,UPDATE')")
    )


async def test_missed_heartbeats(admin_session, service_engine):
    await watch(service_engine, NOW)
    await watch(service_engine, NOW + MINUTE)
    gaps = text(
        "SELECT started_at,ended_at,dropped_samples FROM ingest_gaps WHERE kind='collector_outage'"
    )
    assert not (await admin_session.execute(gaps)).all()
    await watch(service_engine, NOW + 2 * MINUTE)
    await watch(service_engine, NOW + 3 * MINUTE)
    assert (await admin_session.execute(gaps)).one() == (NOW, None, None)
    await receive(service_engine, report(), NOW + 4 * MINUTE)
    assert (await admin_session.execute(gaps)).one() == (NOW, NOW + 4 * MINUTE, None)


async def test_restart_unknown_loss_and_retired_boot(admin_session, service_engine):
    await receive(service_engine, report(), NOW)
    start = NOW + MINUTE
    await receive(service_engine, report(boot_id=str(uuid4()), started=start.isoformat()), start)
    assert not await receive(service_engine, report(seq=2), start + MINUTE)
    assert (
        await admin_session.execute(
            text("""SELECT started_at,ended_at,dropped_samples
        FROM ingest_gaps WHERE kind='collector_outage'""")
        )
    ).one() == (NOW, start, None)
    assert await admin_session.scalar(text("SELECT count(*) FROM collector_health")) == 1


async def test_sequence_hole_and_late_heartbeat(admin_session, service_engine):
    await receive(service_engine, report(), NOW)
    await receive(service_engine, report(seq=3), NOW + 3 * MINUTE)
    assert (
        await admin_session.execute(
            text("""SELECT started_at,ended_at,dropped_samples
        FROM ingest_gaps WHERE kind='collector_outage'""")
        )
    ).one() == (NOW, NOW + 3 * MINUTE, None)


async def test_unmatched_expiry_and_bound(admin_session, service_engine):
    item = dict(listener="trap", address="192.0.2.7", reason="unknown", count=2)
    await admin_session.execute(
        text("""INSERT INTO telemetry_unmatched
        SELECT inet '2001:db8::' + n,'trap','unknown',1,:at,:at FROM generate_series(1,4096)n"""),
        dict(at=NOW),
    )
    await admin_session.commit()
    await receive(service_engine, report(unmatched=[item, item]), NOW)
    assert await admin_session.scalar(text("SELECT count(*) FROM telemetry_unmatched")) == 4096
    await watch(service_engine, NOW + timedelta(days=2))
    assert not await admin_session.scalar(text("SELECT count(*) FROM telemetry_unmatched"))


async def test_health_metadata_only():
    item = dict(listener="trap", address="192.0.2.7", reason="unknown", count=2)
    for fields in (
        dict(message="raw"),
        dict(seq=0),
        dict(seq=True),
        dict(started="2026-01-01"),
        dict(unmatched=[dict(item, reason="raw")]),
        dict(unmatched=[dict(item, address="not-an-address")]),
        dict(unmatched=[dict(item, address="2001:db8::1%payload")]),
        dict(unmatched=[item] * 257),
        dict(drops=[dict(source="flow", reason="overload", count=-1)]),
    ):
        with pytest.raises(ValidationError):
            report(**fields)
    with pytest.raises(ValueError):
        decode(b" " * (128 * 1024 + 1))


async def test_drop_metrics_after_commit_only(admin_session, service_engine):
    from prometheus_client import REGISTRY

    def value(source, reason):
        return (
            REGISTRY.get_sample_value(
                "tod_collector_dropped_total", {"source": source, "reason": reason}
            )
            or 0
        )

    before = value("syslog", "socket")
    unknown = value("trap", "unknown")
    data = report(
        drops=[dict(source="syslog", reason="socket", count=7)],
        unmatched=[dict(listener="trap", address="192.0.2.7", reason="unknown", count=3)],
    )
    await admin_session.execute(
        text(
            "CREATE FUNCTION fail_health() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'fixture'; END $$"
        )
    )
    await admin_session.execute(
        text(
            "CREATE TRIGGER fail_update BEFORE UPDATE ON collector_health FOR EACH ROW EXECUTE FUNCTION fail_health()"
        )
    )
    await admin_session.commit()
    try:
        from sqlalchemy.exc import DBAPIError

        with pytest.raises(DBAPIError):
            await receive(service_engine, data, NOW)
        assert value("syslog", "socket") == before
    finally:
        await admin_session.execute(text("DROP TRIGGER fail_update ON collector_health"))
        await admin_session.execute(text("DROP FUNCTION fail_health()"))
        await admin_session.commit()
    await receive(service_engine, data, NOW)
    await receive(service_engine, data, NOW)
    assert value("syslog", "socket") == before + 7
    assert value("trap", "unknown") == unknown + 3
    for family in REGISTRY.collect():
        if family.name == "tod_collector_dropped":
            assert all(set(sample.labels) == {"source", "reason"} for sample in family.samples)
