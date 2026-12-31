"""A lost rollout runner must never cause an automatic second write."""

import asyncio
import logging
from contextlib import asynccontextmanager
from sqlalchemy import text
from app.database import AdminAsyncSessionLocal

TABLES = {
    "template": ("template_push_jobs", "rollout_id", ["pushing"]),
    "firmware": (
        "firmware_upgrade_jobs",
        "rollout_group_id",
        ["downloading", "uploading", "rebooting", "verifying"],
    ),
}


@asynccontextmanager
async def watch(kind, job):
    table, _, active = TABLES[kind]

    async def beat():
        while True:
            await asyncio.sleep(30)
            try:
                async with AdminAsyncSessionLocal.begin() as db:
                    await db.execute(
                        text(
                            f"UPDATE {table} SET heartbeat=now() WHERE id=:id AND status=ANY(:active)"
                        ),
                        dict(id=job, active=active),
                    )

            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Rollout heartbeat failed (%s)", type(exc).__name__
                )

    task = asyncio.create_task(beat())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def reconcile(db):
    for table, group, active in TABLES.values():
        # A worker may have died between devices. Never start missed windows.
        due = "scheduled_at" if group == "rollout_group_id" else "NULL::timestamptz"
        await db.execute(
            text(f"""
            WITH interrupted AS (
                UPDATE {table} SET status='failed',completed_at=now(),
                    error_message='Worker interrupted. Outcome unknown. Check the device before retrying.'
                WHERE {group} IS NOT NULL AND status=ANY(:active)
                    AND coalesce(heartbeat,started_at)<now()-interval '5 minutes'
                RETURNING {group},tenant_id
            )
            UPDATE {table} j SET status='paused'
            WHERE j.{group} IS NOT NULL AND j.status IN ('pending','scheduled') AND
            (EXISTS (SELECT FROM interrupted i WHERE i.{group}=j.{group} AND i.tenant_id=j.tenant_id)
            OR (coalesce(j.heartbeat,{due},j.created_at)<now()-interval '5 minutes'
                AND NOT EXISTS (SELECT FROM {table} a WHERE a.{group}=j.{group}
                    AND a.tenant_id=j.tenant_id AND (a.status=ANY(:active) OR a.completed_at>now()-interval '5 minutes'))))
        """),
            dict(active=active),
        )
