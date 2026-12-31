"""Use a fresh disposable PostgreSQL cluster. The test creates cluster-wide roles."""

import os
from datetime import UTC, datetime
from uuid import uuid4
import runpy
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy import text
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.integrations.observations import read, save


@pytest.mark.skipif(not os.getenv("TOD_EMPTY_TEST_DB"), reason="requires a disposable database")
async def test_observation_storage():
    engine = create_async_engine(os.environ["TOD_EMPTY_TEST_DB"])
    migration = runpy.run_path(
        str(Path(__file__).parents[2] / "alembic/versions/052_observations.py")
    )

    def apply(conn, action):
        with Operations.context(MigrationContext.configure(conn)):
            migration[action]()

    async with engine.connect() as conn:
        async with conn.begin():
            for role in ("app_user", "tod_service", "poller_user"):
                await conn.execute(text("CREATE ROLE " + role))
            await conn.execute(text("CREATE TABLE tenants (id uuid PRIMARY KEY)"))
            await conn.run_sync(apply, "upgrade")
            tenant = uuid4()
            await conn.execute(text("INSERT INTO tenants VALUES (:id)"), {"id": tenant})
            key = dict(tenant=tenant, provider="unifi", binding=uuid4(), site=uuid4())
            await conn.execute(
                text("CREATE TABLE devices(id uuid,tenant_id uuid,device_type text)")
            )
            await conn.execute(
                text(
                    "CREATE TABLE alert_events(device_id uuid,tenant_id uuid,status text,metric text,severity text,message text,resolved_at timestamptz)"
                )
            )
            await conn.execute(text("GRANT ALL ON devices,alert_events TO app_user"))
            await conn.execute(text("SET LOCAL ROLE app_user"))
            async with AsyncSession(bind=conn) as db:
                at = datetime.now(UTC)
                assert await save(db, key, at, {"claim": {}}) == 1
                assert await save(db, key, at, {"claim": {}}) == 0
                await save(db, key, at, {"health": {"ok": True}, "inventory": {"ids": []}})
                assert len(await read(db, key)) == 3
                assert (await read(db, key, "health"))[0]["payload"] == {"ok": True}
                from app.integrations.observations import reconcile
                from types import SimpleNamespace

                source, target = uuid4(), uuid4()
                binding = SimpleNamespace(
                    tenant_id=tenant, id=key["binding"], snmp_links={source: target}
                )
                await db.execute(
                    text("INSERT INTO devices VALUES (:id,:tenant,'snmp')"),
                    {"id": target, "tenant": tenant},
                )
                for status in ["offline", "offline", "unknown", "online"]:
                    await reconcile(db, binding, {str(source): {"status": status, "gaps": []}})
                    assert (
                        await db.execute(text("SELECT status FROM alert_events"))
                    ).scalars().all() == ["resolved" if status == "online" else "firing"]
                assert not await read(db, dict(key, tenant=uuid4()))
                assert not await db.scalar(text("SELECT count(*) FROM integration_observations"))
            await conn.execute(text("RESET ROLE"))
            await conn.run_sync(apply, "downgrade")
            await conn.rollback()
    await engine.dispose()
