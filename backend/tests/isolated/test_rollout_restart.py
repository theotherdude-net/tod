"""Run against a disposable PostgreSQL database with temporary table privileges."""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.services.rollout_watch import TABLES, reconcile


@pytest.mark.skipif(not os.getenv("TOD_EMPTY_TEST_DB"), reason="requires a disposable database")
@pytest.mark.asyncio
async def test_recovery_is_scoped_and_repeatable():
    engine = create_async_engine(os.environ["TOD_EMPTY_TEST_DB"], hide_parameters=True)
    try:
        async with engine.begin() as db:
            await db.execute(text("SET LOCAL search_path = pg_temp"))
            for table, group, active in TABLES.values():
                await db.execute(
                    text(f"""
                    CREATE TEMP TABLE {table} (
                        tenant_id int, {group} int, status text, error_message text,
                        started_at timestamptz, completed_at timestamptz,
                        scheduled_at timestamptz, heartbeat timestamptz,
                        created_at timestamptz DEFAULT now()
                    ) ON COMMIT DROP
                """)
                )
                for i, phase in enumerate(active):
                    await db.execute(
                        text(f"""
                        INSERT INTO {table} (tenant_id,{group},status,started_at,heartbeat)
                        VALUES (1,:i,:phase,now()-interval '8 minutes',now()-interval '6 minutes'),
                               (1,:i,'pending',NULL,NULL),
                               (2,:i,:phase,now()-interval '8 minutes',now()),
                               (2,:i,'pending',NULL,NULL)
                    """),
                        dict(i=i, phase=phase),
                    )
            for _ in range(2):
                await reconcile(db)
                for table, group, active in TABLES.values():
                    rows = (
                        await db.execute(
                            text(f"""
                        SELECT tenant_id,{group},status,completed_at IS NOT NULL,
                               coalesce(error_message LIKE '%Outcome unknown%',false)
                        FROM {table}
                    """)
                        )
                    ).all()
                    assert len(rows) == 4 * len(active)
                    for i, phase in enumerate(active):
                        assert (1, i, "failed", True, True) in rows
                        assert (1, i, "paused", False, False) in rows
                        assert (2, i, phase, False, False) in rows
                        assert (2, i, "pending", False, False) in rows
    finally:
        await engine.dispose()
