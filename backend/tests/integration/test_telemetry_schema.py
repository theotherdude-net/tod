"""Storage contracts for the API-owned collector projections."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

EVENT = text("""
    INSERT INTO telemetry_events
        (received_at,id,tenant_id,device_id,source,match,binding_id,binding_revision,
         source_address,collector,message)
    VALUES (now(),:id,:tenant,:device,'syslog','agent',:binding,1,
            '192.0.2.1','fixture','link up')
""")
BINDING = text("""
    INSERT INTO telemetry_bindings
        (id,tenant_id,device_id,collector,path,listener,protocol,address,enabled)
    VALUES (:binding,:tenant,:device,'fixture','agent',:listener,'syslog','192.0.2.1',true)
""")


async def test_events_forced_rls(
    admin_session, app_session_factory, create_test_tenant, create_test_device
):
    db = admin_session
    ids = []
    for listener in ("first", "second"):
        tenant = await create_test_tenant(db)
        device = await create_test_device(db, tenant.id, ip_address="192.0.2.1")
        row = dict(
            tenant=tenant.id, device=device.id, id=uuid4(), binding=uuid4(), listener=listener
        )
        await db.execute(BINDING, row)
        await db.execute(EVENT, row)
        ids.append(row)
    await db.commit()
    assert (
        await db.scalar(
            text("""
        SELECT count(*) FROM pg_class WHERE relrowsecurity AND relforcerowsecurity
          AND relname IN ('telemetry_bindings','telemetry_events','telemetry_retention','telemetry_usage')
    """)
        )
        == 4
    )
    assert await db.scalar(
        text("""
        SELECT time_interval=interval '1 day' FROM timescaledb_information.dimensions
        WHERE hypertable_name='telemetry_events' AND column_name='received_at'
    """)
    )
    for row in ids:
        async with app_session_factory(str(row["tenant"])) as scoped:
            assert (await scoped.scalars(text("SELECT id FROM telemetry_events"))).all() == [
                row["id"]
            ]
    async with app_session_factory() as unscoped:
        assert not await unscoped.scalar(text("SELECT count(*) FROM telemetry_events"))
    await db.execute(text("DELETE FROM devices WHERE id=:device"), ids[0])
    assert (
        await db.execute(
            text("SELECT tenant_id,device_id FROM telemetry_events WHERE id=:id"), ids[0]
        )
    ).one() == (ids[0]["tenant"], None)
    await db.execute(text("DELETE FROM tenants WHERE id=:tenant"), ids[1])
    assert await db.scalar(text("SELECT count(*) FROM telemetry_events")) == 1


async def test_cross_tenant_device_rejected(admin_session, create_test_tenant, create_test_device):
    db = admin_session
    a, b = await create_test_tenant(db), await create_test_tenant(db)
    device = await create_test_device(db, a.id, ip_address="192.0.2.1")
    row = dict(tenant=a.id, device=device.id, id=uuid4(), binding=uuid4(), listener="first")
    await db.execute(BINDING, row)
    for statement in (BINDING, EVENT):
        with pytest.raises(IntegrityError) as caught:
            async with db.begin_nested():
                await db.execute(
                    statement, dict(row, tenant=b.id, binding=uuid4(), listener="other")
                )
        assert caught.value.orig.sqlstate == "23503"
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(BINDING, dict(row, binding=uuid4()))
    assert caught.value.orig.sqlstate == "23505"


async def test_retention_bounds_and_scoped_writes(
    admin_session, app_session_factory, create_test_tenant
):
    first = await create_test_tenant(admin_session)
    second = await create_test_tenant(admin_session)
    await admin_session.commit()
    insert = text("""INSERT INTO telemetry_retention(tenant_id,source,days,max_bytes)
        VALUES (:tenant,'syslog',:days,:limit)""")
    async with app_session_factory(str(first.id)) as scoped:
        for days, limit in [(0, 1), (91, 1), (30, 0)]:
            with pytest.raises(IntegrityError) as caught:
                async with scoped.begin_nested():
                    await scoped.execute(insert, dict(tenant=first.id, days=days, limit=limit))
            assert caught.value.orig.sqlstate == "23514"
        await scoped.execute(insert, dict(tenant=first.id, days=90, limit=1))
        with pytest.raises(DBAPIError) as denied:
            await scoped.execute(insert, dict(tenant=second.id, days=30, limit=1))
        assert denied.value.orig.sqlstate == "42501"


async def test_collector_has_no_database_access(admin_engine):
    async with admin_engine.connect() as db:
        assert not await db.scalar(
            text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname='collector')")
        )
        for table in (
            "telemetry_events",
            "telemetry_bindings",
            "telemetry_usage",
            "telemetry_retention",
            "telemetry_unmatched",
            "collector_health",
        ):
            assert not await db.scalar(
                text("SELECT has_table_privilege('poller_user',:t,'SELECT,INSERT,UPDATE,DELETE')"),
                {"t": table},
            )
            assert await db.scalar(
                text("SELECT has_table_privilege('tod_service',:t,'SELECT')"), {"t": table}
            )
            if table in ("telemetry_unmatched", "collector_health"):
                assert not await db.scalar(
                    text("SELECT has_table_privilege('app_user',:t,'SELECT,INSERT,UPDATE,DELETE')"),
                    {"t": table},
                )


async def test_snapshot_excludes_credentials(admin_engine):
    async with admin_engine.connect() as db:
        keys = await db.scalars(
            text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name='telemetry_bindings'
        """)
        )
        assert set(keys) == set(
            "id revision tenant_id site_id device_id collector path listener protocol address enabled created_by created_at".split()
        )


@pytest.mark.skipif(not os.getenv("TOD_EMPTY_TEST_DB"), reason="requires a disposable cluster")
async def test_upgrade_downgrade_upgrade():
    def migrate(conn, action, target):
        cfg = Config()
        cfg.set_main_option("script_location", "alembic")
        cfg.attributes["connection"] = conn
        action(cfg, target)

    engine = create_async_engine(os.environ["TOD_EMPTY_TEST_DB"], hide_parameters=True)
    try:
        async with engine.connect() as db:
            assert not await db.scalar(text("SELECT to_regclass('public.tenants')"))
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
            await db.execute(text("CREATE ROLE app_user"))
            await db.execute(text("CREATE ROLE poller_user BYPASSRLS"))
            await db.run_sync(migrate, command.upgrade, "067")
            tenant = uuid4()
            await db.execute(
                text("INSERT INTO tenants(id,name) VALUES (:t,'fixture')"), {"t": tenant}
            )
            marked = False
            for action, target in [
                (command.upgrade, "068"),
                (command.downgrade, "067"),
                (command.upgrade, "068"),
            ]:
                await db.run_sync(migrate, action, target)
                assert await db.scalar(text("SELECT version_num FROM alembic_version")) == target
                if not marked:
                    await db.execute(text("SELECT record_collector_gap(now(),now(),NULL)"))
                    await db.execute(
                        text("""INSERT INTO ingest_gaps(kind,started_at,reason)
                        VALUES ('poller_outage',now(),'poller')""")
                    )
                    marked = True
                assert dict(
                    (await db.execute(text("SELECT kind,dropped_samples FROM ingest_gaps"))).all()
                ) == {"collector_outage": None if target == "068" else -1, "poller_outage": 0}
                assert await db.scalar(
                    text("SELECT to_regclass('public.telemetry_events') IS NOT NULL")
                ) == (target == "068")
                assert (
                    await db.scalar(text("SELECT count(*) FROM tenants WHERE id=:t"), {"t": tenant})
                    == 1
                )
            await db.rollback()
    finally:
        await engine.dispose()
