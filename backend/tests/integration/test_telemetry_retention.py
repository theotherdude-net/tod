"""Exercise database expiry using the actual service login on disposable clusters."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.services.telemetry_retention import sweep

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2020, 12, 23, 12, tzinfo=UTC)


async def seed(db, days=30, limit=2**31):
    tenant = uuid4()
    await db.execute(
        text("INSERT INTO tenants(id,name) VALUES (:id,:name)"), {"id": tenant, "name": str(tenant)}
    )
    await db.execute(
        text("""INSERT INTO telemetry_retention(tenant_id,source,days,max_bytes)
        VALUES (:id,'syslog',:days,:limit)"""),
        dict(id=tenant, days=days, limit=limit),
    )
    await db.commit()
    return tenant


async def add(db, tenant, age, n=1, source="syslog"):
    await db.execute(
        text("""
      WITH added AS (
        INSERT INTO telemetry_events AS e(received_at,id,tenant_id,source,match,binding_id,
            binding_revision,source_address,collector,message)
        SELECT :at,gen_random_uuid(),:tenant,:source,'bound',gen_random_uuid(),1,
            '192.0.2.1','fixture','unique event' FROM generate_series(1,CAST(:n AS integer))
        RETURNING e.*
      )
      INSERT INTO telemetry_usage (tenant_id,source,day,rows,bytes)
      SELECT tenant_id,source,(received_at AT TIME ZONE 'UTC')::date,count(*),sum(pg_column_size(added))
      FROM added GROUP BY 1,2,3
      ON CONFLICT (tenant_id,source,day) DO UPDATE SET rows=telemetry_usage.rows+excluded.rows,
      bytes=telemetry_usage.bytes+excluded.bytes
    """),
        dict(at=NOW - timedelta(hours=age), tenant=tenant, n=n, source=source),
    )
    await db.commit()


async def test_shorter_tenant_limit_leaves_other_tenant(admin_session, service_engine):
    db = admin_session
    first = await seed(db, 1)
    second = await seed(db)
    await add(db, first, 25)
    await add(db, first, 24)
    await add(db, first, 25, source="trap")
    await add(db, second, 25)
    async with service_engine.connect() as conn:
        removed = await sweep(conn, NOW)
    assert [(r.tenant_id, r.source, r.rows) for r in removed] == [(first, "syslog", 1)]
    assert await db.scalar(text("SELECT count(*) FROM telemetry_events")) == 3
    assert await db.scalar(text("SELECT sum(rows) FROM telemetry_usage")) == 3
    assert await db.scalar(text("SELECT min(bytes) FROM telemetry_usage")) > 0


async def test_storage_limit_records_gap(admin_session, service_engine):
    db = admin_session
    tenant = await seed(db, limit=1000)
    await add(db, tenant, 48, 10001)
    await add(db, tenant, 1)
    async with service_engine.connect() as conn:
        removed = await sweep(conn, NOW)
        assert await sweep(conn, NOW) == []
    assert sum(r.rows for r in removed) == 10001
    assert await db.scalar(text("SELECT received_at FROM telemetry_events")) == NOW - timedelta(
        hours=1
    )
    assert await db.scalar(text("SELECT sum(rows) FROM telemetry_usage")) == 1
    gap = (
        await db.execute(
            text("""SELECT stream,started_at,ended_at,dropped_samples FROM ingest_gaps
         WHERE kind='storage_limit' AND tenant_id=:id"""),
            {"id": tenant},
        )
    ).one()
    assert gap == (
        "syslog",
        datetime(2020, 12, 21, tzinfo=UTC),
        datetime(2020, 12, 22, tzinfo=UTC),
        10001,
    )


async def test_expired_text_not_searchable(admin_session, service_engine, app_session_factory):
    db = admin_session
    tenant = await seed(db)
    await add(db, tenant, 24 * 100)
    async with service_engine.connect() as conn:
        await sweep(conn, NOW)
    async with app_session_factory(str(tenant)) as scoped:
        assert not await scoped.scalar(
            text("SELECT count(*) FROM telemetry_events WHERE message ILIKE '%unique%'")
        )
    assert not await db.scalar(text("SELECT count(*) FROM telemetry_usage"))
    assert not await db.scalar(
        text(
            "SELECT count(*) FROM timescaledb_information.chunks WHERE hypertable_name='telemetry_events' AND range_end < :cutoff"
        ),
        dict(cutoff=NOW - timedelta(days=90)),
    )


async def test_two_workers_sweep_once(admin_session, service_engine):
    tenant = await seed(admin_session, 1)
    await add(admin_session, tenant, 48, 20)
    async with service_engine.connect() as one, service_engine.connect() as two:
        results = await asyncio.gather(sweep(one, NOW), sweep(two, NOW))
        assert sorted(sum(r.rows for r in rows) for rows in results) == [0, 20]
        assert not await one.scalar(
            text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()")
        )


async def test_retention_functions_are_service_only(admin_engine):
    async with admin_engine.connect() as db:
        for signature in (
            "record_telemetry_eviction(uuid,text,date,integer)",
            "drop_expired_telemetry(timestamptz)",
        ):
            for role in ("app_user", "poller_user", "tod_service"):
                assert await db.scalar(
                    text("SELECT has_function_privilege(:role,:signature,'EXECUTE')"),
                    dict(role=role, signature=signature),
                ) == (role == "tod_service")


async def test_interrupted_eviction_resumes_only_the_original_day(
    admin_session, service_engine, monkeypatch
):
    from app.services import telemetry_retention as retention
    from sqlalchemy.ext.asyncio import AsyncConnection

    db = admin_session
    tenant = await seed(db, limit=1000)
    await add(db, tenant, 48, 11)
    await add(db, tenant, 1)
    original = AsyncConnection.execute
    batches = 0

    async def interrupt(conn, query, *args, **kwargs):
        nonlocal batches
        if query is retention._DELETE:
            batches += 1
            if batches == 2:
                raise asyncio.CancelledError
        return await original(conn, query, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(retention, "BATCH", 10)
        patch.setattr(AsyncConnection, "execute", interrupt)
        async with service_engine.connect() as conn:
            with pytest.raises(asyncio.CancelledError):
                await sweep(conn, NOW)
    assert await db.scalar(text("SELECT count(*) FROM telemetry_events")) == 2
    async with service_engine.connect() as conn:
        removed = await sweep(conn, NOW)
    assert sum(r.rows for r in removed) == 1
    assert await db.scalar(text("SELECT sum(rows) FROM telemetry_usage")) == 1
    assert (
        await db.scalar(
            text("SELECT dropped_samples FROM ingest_gaps WHERE tenant_id=:t"), {"t": tenant}
        )
        == 11
    )


async def _old_event(db, tenant):
    """An event old enough to drop, with no usage row that would keep its chunk."""
    await db.execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,source,match,binding_id,
            binding_revision,source_address,collector,message)
        VALUES (now() - interval '100 days',gen_random_uuid(),:t,'syslog','bound',
            gen_random_uuid(),1,'192.0.2.1','fixture','old event')"""),
        dict(t=tenant),
    )
    await db.commit()


@pytest.mark.parametrize("due", [False, True])
async def test_expiry_does_not_wait_behind_a_reader(
    admin_session, admin_engine, service_engine, due
):
    """Dropping a chunk needs the strongest lock on devices; readers would queue behind it."""
    tenant = await seed(admin_session)
    if due:
        await _old_event(admin_session, tenant)
    count = text("SELECT count(*) FROM telemetry_events WHERE tenant_id=:t")
    expire = text("SELECT public.drop_expired_telemetry(now())")
    async with admin_engine.connect() as reader, service_engine.connect() as service:
        await reader.execute(text("SELECT count(*) FROM devices"))  # holds its lock until closed
        await asyncio.wait_for(service.execute(expire), 15)
        await service.commit()
        assert await admin_session.scalar(count, dict(t=tenant)) == int(due)
        await admin_session.commit()  # or this session's own read would hold up the drop
        await reader.rollback()
        await service.execute(expire)
        await service.commit()
    assert await admin_session.scalar(count, dict(t=tenant)) == 0


async def test_link_health_expires_in_the_sweep_alone(admin_engine):
    async with admin_engine.connect() as db:
        assert not await db.scalar(
            text("""SELECT count(*) FROM timescaledb_information.jobs
                WHERE proc_name='policy_retention' AND hypertable_name='interface_health'""")
        )


async def test_link_health_older_than_fourteen_days_goes_in_the_sweep(
    admin_session, service_engine
):
    """The collector setting plays no part: the sweep is all that expires link health."""
    db = admin_session
    tenant, device = await seed(db), uuid4()
    await db.execute(
        text(
            "INSERT INTO devices (id,tenant_id,hostname,ip_address) VALUES (:d,:t,'r1','192.0.2.9')"
        ),
        dict(d=device, t=tenant),
    )
    for days in (13, 16):
        await db.execute(
            text("""INSERT INTO interface_health (time,tenant_id,device_id,interface,oper_up)
            VALUES (now() - make_interval(days => :days),:t,:d,'ether1',true)"""),
            dict(days=days, t=tenant, d=device),
        )
    await db.commit()
    async with service_engine.connect() as conn:
        await sweep(conn, datetime.now(UTC))
    kept = await db.scalars(
        text("""SELECT extract(day FROM now() - time)::int FROM interface_health
        WHERE tenant_id=:t"""),
        dict(t=tenant),
    )
    assert kept.all() == [13]


@pytest.mark.parametrize("old, calls", [(False, 1), (True, 2)])
async def test_expiry_is_asked_again_only_after_something_was_deleted(
    admin_session, service_engine, monkeypatch, old, calls
):
    """Each ask can wait on locks, so a sweep with nothing to delete asks once."""
    from app.services import telemetry_retention

    db = admin_session
    tenant = await seed(db)
    await add(db, tenant, 24 * 100 if old else 1)
    await db.commit()
    monkeypatch.setattr(
        telemetry_retention,
        "_EXPIRE",
        text("SELECT public.drop_expired_telemetry(:cutoff), nextval('pg_temp.asked')"),
    )
    async with service_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(text("CREATE TEMP SEQUENCE asked"))
        await sweep(conn, NOW)
        async with conn.begin():
            assert await conn.scalar(text("SELECT last_value FROM pg_temp.asked")) == calls


async def test_busy_owner_yields_and_next_slice_finishes_backlog(
    admin_session, service_engine, monkeypatch
):
    from app.services import telemetry_retention as retention

    db = admin_session
    first, second = sorted([await seed(db, days=1), await seed(db, days=1)])
    for tenant in (first, second):
        await add(db, tenant, 25, n=5)
        await add(db, tenant, 24)
    monkeypatch.setattr(retention, "BATCH", 2)
    progress = retention.Progress()
    async with service_engine.connect() as conn:
        for tenant in (first, second):
            removed = await sweep(conn, NOW, progress, seconds=0)
            assert [(r.tenant_id, r.rows) for r in removed] == [(tenant, 2)]
            assert progress.pending
        removed = await sweep(conn, NOW, progress)
        assert sum(r.rows for r in removed) == 6
        assert not progress.pending
        assert await sweep(conn, NOW) == []
    assert await db.scalar(text("SELECT sum(rows) FROM telemetry_usage")) == 2
    assert await db.scalar(
        text("SELECT min(received_at) FROM telemetry_events")
    ) == NOW - timedelta(hours=24)


async def test_continuations_do_not_repeat_whole_chunk_maintenance(
    admin_session, service_engine, monkeypatch
):
    from app.services import telemetry_retention as retention

    tenant = await seed(admin_session, days=1)
    await add(admin_session, tenant, 25, n=5)
    monkeypatch.setattr(retention, "BATCH", 2)
    monkeypatch.setattr(retention, "_EXPIRE", text("SELECT nextval('pg_temp.asked')"))
    progress = retention.Progress()
    async with service_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(text("CREATE TEMP SEQUENCE asked"))
        for _ in range(2):
            await sweep(conn, NOW, progress, seconds=0)
            async with conn.begin():
                assert await conn.scalar(text("SELECT last_value FROM pg_temp.asked")) == 1
        await sweep(conn, NOW, progress)
        async with conn.begin():
            assert await conn.scalar(text("SELECT last_value FROM pg_temp.asked")) == 2
