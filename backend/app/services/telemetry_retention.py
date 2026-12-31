"""Expire events and flow minutes on one dedicated service connection, in short transactions."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

BATCH = 10_000


@dataclass(frozen=True)
class Deletion:
    tenant_id: UUID
    source: str
    rows: int
    reason: str


@dataclass
class Progress:
    """Scheduling hints only. After restart the usage ledger is sufficient to resume."""

    after: tuple[UUID, str] | None = (UUID(int=0), "")
    queue: deque[tuple[UUID, str, datetime | None]] = field(default_factory=deque)

    started: bool = False
    deleted: bool = False

    @property
    def pending(self) -> bool:
        return bool(self.queue) or self.after is not None


# Usage and rows are inserted together. Page by owner so a sweep never
# materializes the fleet.
_NEXT = text("""
    SELECT tenant_id,source FROM telemetry_usage
    WHERE source IN ('syslog','trap','flow','check') AND (tenant_id,source) > (:tenant,:source)
    ORDER BY tenant_id,source LIMIT 1
""")
_OLDEST = text("""
    SELECT u.day,u.evict_before,coalesce(r.days,30) AS days,
        sum(u.bytes) OVER () > coalesce(r.max_bytes,2147483648) AS over_limit
    FROM telemetry_usage u LEFT JOIN telemetry_retention r USING(tenant_id,source)
    WHERE u.tenant_id=:tenant AND u.source=:source ORDER BY u.day LIMIT 1
""")


def _delete(table, at, rest, mine):
    # A tuple location is valid only within this statement. Include the chunk OID
    # because physical row numbers repeat across Timescale chunks.
    return text(f"""
    WITH expired AS (
        SELECT tableoid,ctid FROM {table}
        WHERE tenant_id=:tenant AND {mine}
          AND {at}>=:start AND {at}<:stop
        ORDER BY {at},{rest} LIMIT :batch
    ), removed AS (
        DELETE FROM {table} e USING expired x
        WHERE e.tableoid=x.tableoid AND e.ctid=x.ctid
          AND e.{at}>=:start AND e.{at}<:stop
          AND e.tenant_id=:tenant AND {mine}
        RETURNING e.*
    )
    SELECT count(*) AS n, coalesce(sum(pg_column_size(removed)),0) AS bytes,
           max(removed.{at}) AS last_at FROM removed
""")


_DELETE = _delete("telemetry_events", "received_at", "id", "source=:source")
_DELETE_FLOWS = _delete("flow_minutes", "minute", "batch_id,seq", "'flow'=:source")
_DELETE_CHECKS = _delete("check_results", "at", "id", "'check'=:source")
_DELETES = dict(flow=_DELETE_FLOWS, check=_DELETE_CHECKS)


async def _clean_source(db, owner, now, seek):
    evicting = None
    while True:
        async with db.begin():
            state = (await db.execute(_OLDEST, owner)).first()
            if not state:
                break
            start = datetime.combine(state.day, datetime.min.time(), UTC)
            end = start + timedelta(days=1)
            cutoff = now - timedelta(days=state.days)
            if state.evict_before:
                stop = state.evict_before
                reason = "storage_limit"
            elif start < cutoff and evicting != state.day:
                stop = min(end, cutoff)
                reason = "expired"
            elif state.over_limit or evicting == state.day:
                evicting = state.day
                stop = min(end, now)
                reason = "storage_limit"
            else:
                break
            params = dict(owner, start=start, stop=stop, batch=BATCH)
            # Revisit the boundary timestamp, since a single minute can span many batches.
            lower = seek if seek and start <= seek < stop else start
            # A generic flow plan can scan every other tenant's minutes for a small tenant.
            if owner["source"] == "flow":
                await db.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
            removed = (
                await db.execute(_DELETES.get(owner["source"], _DELETE), dict(params, start=lower))
            ).one()
            day_empty = False
            if removed.n:
                usage = dict(
                    owner,
                    day=state.day,
                    n=removed.n,
                    size=removed.bytes,
                    resume=stop if reason == "storage_limit" and removed.n == BATCH else None,
                )
                await db.execute(
                    text("""
                    UPDATE telemetry_usage SET rows=rows-:n,bytes=greatest(0,bytes-:size),
                        evict_before=:resume
                    WHERE tenant_id=:tenant AND source=:source AND day=:day
                """),
                    usage,
                )
                cleared = await db.execute(
                    text("""
                    DELETE FROM telemetry_usage WHERE tenant_id=:tenant AND source=:source
                       AND day=:day AND rows=0
                """),
                    usage,
                )
                day_empty = cleared.rowcount == 1
            if owner["source"] == "flow" and (removed.n < BATCH or day_empty):
                # What the exporter said about those minutes goes with them.
                await db.execute(
                    text("""DELETE FROM flow_exporters
                        WHERE tenant_id=:tenant AND minute>=:start AND minute<:stop"""),
                    params,
                )
            if removed.n:
                if reason == "storage_limit":
                    await db.execute(
                        text("SELECT public.record_telemetry_eviction(:tenant,:source,:day,:n)"),
                        usage,
                    )
                return (
                    Deletion(owner["tenant"], owner["source"], removed.n, reason),
                    removed.last_at if removed.n == BATCH else None,
                )
            elif state.evict_before:
                await db.execute(
                    text("""
                    UPDATE telemetry_usage SET evict_before=NULL
                    WHERE tenant_id=:tenant AND source=:source AND day=:day
                """),
                    dict(owner, day=state.day),
                )
                evicting = None
            elif reason == "expired" and state.over_limit:
                evicting = state.day
            else:
                break
    return None, None


async def _run_batches(db, now, progress, deadline):
    removed = []
    while progress.pending:
        if progress.after is not None:
            tenant, source = progress.after
            async with db.begin():
                key = (await db.execute(_NEXT, dict(tenant=tenant, source=source))).first()
            if not key:
                progress.after = None
                continue
            tenant, source = progress.after = (key.tenant_id, key.source)
            seek = None
        else:
            tenant, source, seek = progress.queue.popleft()
        try:
            deletion, resume = await _clean_source(
                db, dict(tenant=tenant, source=source), now, seek
            )
        except BaseException:
            progress.queue.append((tenant, source, seek))
            raise
        if deletion:
            progress.deleted = True
            removed.append(deletion)
            progress.queue.append((tenant, source, resume))
        if monotonic() >= deadline:
            break
    return removed


_EXPIRE = text("SELECT public.drop_expired_telemetry(:cutoff)")


async def sweep(
    session: AsyncConnection,
    now: datetime,
    progress: Progress | None = None,
    *,
    seconds: float = 45,
) -> list[Deletion]:
    """The session lock must stay on one physical connection across commits."""
    if session.in_transaction():
        raise ValueError("Retention needs a dedicated connection")
    deadline = monotonic() + seconds
    if progress is None:
        progress = Progress()
    elif not progress.pending:
        progress.after = (UUID(int=0), "")
        progress.started = progress.deleted = False
    try:
        async with asyncio.timeout(60):
            async with session.begin():
                if not await session.scalar(
                    text("SELECT pg_try_advisory_lock(hashtext('tod.telemetry.retention'))")
                ):
                    return []
            # Whole-day maintenance scans exporter history. Run it at sweep boundaries
            # rather than repeating the scan on every continuation.
            cutoff = dict(cutoff=now - timedelta(days=90))
            if not progress.started:
                progress.started = True
                async with session.begin():
                    await session.execute(_EXPIRE, cutoff)
            removed = await _run_batches(session, now, progress, deadline)
            async with session.begin():
                if progress.deleted and not progress.pending:
                    await session.execute(_EXPIRE, cutoff)
                await session.execute(
                    text("SELECT pg_advisory_unlock(hashtext('tod.telemetry.retention'))")
                )
    except BaseException:
        # Never return a session-level lock to the pool on timeout or cancellation.
        await session.invalidate()
        raise
    return removed
