"""Retention cleanup service — deletes config snapshots older than CONFIG_RETENTION_DAYS.

Runs as an APScheduler IntervalTrigger job (every 24h). CASCADE FK constraints
on router_config_diffs and router_config_changes handle associated data automatically.
"""

from datetime import UTC, datetime, timedelta
import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from prometheus_client import Counter, Histogram
from sqlalchemy import text

from app.config import settings
from app.database import AdminAsyncSessionLocal
from app.services.telemetry_retention import Progress, sweep
from app.services.traffic_rollups import refresh_traffic_windows

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None

# Prometheus metrics
config_snapshots_cleaned_total = Counter(
    "config_snapshots_cleaned_total",
    "Cumulative count of expired config snapshots deleted by retention cleanup",
)
config_retention_cleanup_duration_seconds = Histogram(
    "config_retention_cleanup_duration_seconds",
    "Duration of retention cleanup execution",
)


async def cleanup_expired_snapshots() -> int:
    """Delete config snapshots older than CONFIG_RETENTION_DAYS.

    CASCADE FK constraints on router_config_diffs and router_config_changes
    automatically remove associated rows.

    Returns the number of deleted snapshots.
    """
    days = settings.CONFIG_RETENTION_DAYS

    with config_retention_cleanup_duration_seconds.time():
        async with AdminAsyncSessionLocal() as session:
            result = await session.execute(
                text(
                    "DELETE FROM router_config_snapshots "
                    "WHERE collected_at < NOW() - make_interval(days => :days)"
                ),
                {"days": days},
            )
            await session.commit()
            deleted = result.rowcount

    config_snapshots_cleaned_total.inc(deleted)
    logger.info(
        "retention cleanup complete", extra={"deleted_snapshots": deleted, "retention_days": days}
    )
    return deleted


KEY_ACCESS_BATCH = 10_000
# A long record from an earlier version is folded over several hours, not in one go.
KEY_ACCESS_BATCHES = 100


async def fold_key_access() -> int:
    """Turn uses of a credential older than 90 days into daily totals. The database holds the age."""
    folded = 0
    async with AdminAsyncSessionLocal() as session:
        organizations = list(await session.scalars(text("SELECT id FROM tenants")))
        await session.commit()
        batches = KEY_ACCESS_BATCHES
        for organization in organizations:
            while batches:
                batches -= 1
                done = await session.scalar(
                    text("SELECT public.fold_key_access(:org,:batch)"),
                    {"org": organization, "batch": KEY_ACCESS_BATCH},
                )
                await session.commit()
                folded += done
                if done < KEY_ACCESS_BATCH:
                    break
    if folded:
        logger.info("Folded %d old credential uses into daily totals", folded)
    return folded


async def cleanup_telemetry(progress: Progress) -> None:
    from app.database import engine

    try:
        async with engine.connect() as connection:
            removed = await sweep(connection, datetime.now(UTC), progress)
    except TimeoutError:
        logger.warning("Telemetry retention timed out. Retrying in 15 seconds.")
    else:
        if removed:
            logger.info("Telemetry retention removed %d events", sum(item.rows for item in removed))
        if not progress.pending:
            return
    if _scheduler:
        _scheduler.modify_job(
            "telemetry_retention", next_run_time=datetime.now(UTC) + timedelta(seconds=15)
        )


async def start_retention_scheduler() -> None:
    """Start APScheduler with a 24-hour interval job for retention cleanup."""
    global _scheduler
    _scheduler = AsyncIOScheduler(timezone="UTC")
    _scheduler.add_job(
        cleanup_expired_snapshots,
        trigger=IntervalTrigger(hours=24, jitter=3600),
        id="retention_cleanup",
        name="Config snapshot retention cleanup",
        max_instances=1,
        replace_existing=True,
    )
    _scheduler.add_job(
        refresh_traffic_windows, "interval", minutes=1, id="traffic_rollups", max_instances=1
    )
    # Not only the collector's tables: check results and link health expire here too.
    _scheduler.add_job(
        cleanup_telemetry,
        "interval",
        hours=1,
        id="telemetry_retention",
        max_instances=1,
        args=[Progress()],
        next_run_time=datetime.now(UTC) + timedelta(seconds=30),
    )
    _scheduler.add_job(
        fold_key_access, "interval", hours=1, id="key_access_days", jitter=600, max_instances=1
    )
    _scheduler.start()
    logger.info(
        "retention scheduler started (every 24h, retention_days=%d)",
        settings.CONFIG_RETENTION_DAYS,
    )


async def stop_retention_scheduler() -> None:
    """Gracefully shutdown the retention scheduler."""
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("retention scheduler stopped")
