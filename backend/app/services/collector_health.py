"""Health for the main collector. Only the authenticated broker subject selects it."""

import json
from datetime import datetime, timedelta
from functools import cache
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, IPvAnyAddress, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

MAX_SILENCE = timedelta(seconds=90)
Positive = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Count = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Drop(Metadata):
    binding_id: UUID | None = None
    revision: Positive | None = None
    source: Literal["syslog", "trap", "flow"]
    reason: Literal[
        "overload",
        "oversize",
        "socket",
        "rate_limit",
        "byte_limit",
        "invalid",
        "shutdown",
        "publish_failed",
        "overflow",
        "unsupported_inform",
        # Flows whose bytes were stored without their addresses, and which limit caused it.
        "key_share",
        "key_table",
    ]
    count: Count


class Unmatched(Metadata):
    address: IPvAnyAddress
    listener: Literal["syslog", "trap", "netflow", "sflow"]
    reason: Literal["hidden", "stale", "unverified", "unknown", "ambiguous"]
    count: Count

    @field_validator("address")
    @classmethod
    def unscoped(cls, value):
        if getattr(value, "scope_id", None):
            raise ValueError("Expected an address without a zone")
        return value


class Report(Metadata):
    boot_id: UUID
    started: AwareDatetime
    seq: Positive
    drops: list[Drop] = Field(default_factory=list, max_length=256)
    unmatched: list[Unmatched] = Field(default_factory=list, max_length=256)


def decode(data: bytes) -> Report:
    if len(data) > 128 * 1024:
        raise ValueError("Health metadata too large")
    return Report.model_validate_json(data)


# Lock one row across API workers, including first contact. Keep just the
# current boot and a start-time watermark, never an unbounded list of IDs.
async def _lock(db, now):
    await db.execute(
        text("""INSERT INTO collector_health(collector,boot_id,seq,last_seen)
        VALUES ('main',:empty,0,:now) ON CONFLICT DO NOTHING"""),
        dict(empty=UUID(int=0), now=now),
    )
    return (
        await db.execute(
            text("""SELECT boot_id,seq,last_seen,started
        FROM collector_health WHERE collector='main' FOR UPDATE""")
        )
    ).one()


_GAP = text("SELECT public.record_collector_gap(:start,:stop,CAST(:drops AS jsonb))")
_UNMATCHED = text("""
    INSERT INTO telemetry_unmatched AS u(address,listener,reason,count,first_seen,last_seen)
    SELECT address,listener,reason,sum(count),:now,:now
    FROM jsonb_to_recordset(CAST(:items AS jsonb)) d(address inet,listener text,reason text,count integer)
    GROUP BY address,listener,reason
    ON CONFLICT (address,listener,reason) DO UPDATE
    SET count=u.count+excluded.count,last_seen=greatest(u.last_seen,excluded.last_seen)
""")
_TRIM = text("""
    DELETE FROM telemetry_unmatched WHERE (address,listener,reason) IN (
        SELECT address,listener,reason FROM telemetry_unmatched
        ORDER BY last_seen DESC,address,listener,reason OFFSET 4096)
""")


async def watch(engine: AsyncEngine, now: datetime) -> None:
    """Run independently of broker availability, even before the first report."""
    async with engine.begin() as db:
        state = await _lock(db, now)
        if now - state.last_seen >= MAX_SILENCE:
            await db.execute(_GAP, dict(start=state.last_seen, stop=None, drops=None))
        await db.execute(
            text("DELETE FROM telemetry_unmatched WHERE last_seen<=:cutoff"),
            dict(cutoff=now - timedelta(days=1)),
        )


@cache
def _drops():
    from prometheus_client import Counter

    return Counter(
        "tod_collector_dropped_total",
        "Collector losses committed by this API worker",
        ("source", "reason"),
    )


async def receive(engine: AsyncEngine, report: Report, now: datetime) -> bool:
    """Commit report and watermark together. A replay never refreshes liveness."""
    if not report.boot_id.int or report.started > now + timedelta(seconds=5):
        raise ValueError("Invalid boot identity or time")
    async with engine.begin() as db:
        state = await _lock(db, now)
        restart = report.boot_id != state.boot_id
        if restart:
            if state.started and report.started <= state.started:
                return False
        elif report.started != state.started or report.seq <= state.seq:
            return False
        now = max(now, state.last_seen)
        interval = dict(start=state.last_seen, stop=now)
        if (
            (restart and state.seq)
            or report.seq > state.seq + 1
            or now - state.last_seen >= MAX_SILENCE
        ):
            await db.execute(_GAP, dict(interval, drops=None))
        if report.drops:
            await db.execute(
                _GAP,
                dict(interval, drops=json.dumps([d.model_dump(mode="json") for d in report.drops])),
            )
        if report.unmatched:
            await db.execute(
                _UNMATCHED,
                dict(
                    now=now, items=json.dumps([d.model_dump(mode="json") for d in report.unmatched])
                ),
            )
            await db.execute(_TRIM)
        await db.execute(
            text("""UPDATE collector_health
            SET boot_id=:boot,seq=:seq,last_seen=:now,started=:started WHERE collector='main'"""),
            dict(boot=report.boot_id, seq=report.seq, now=now, started=report.started),
        )
    for drop in report.drops:
        _drops().labels(drop.source, drop.reason).inc(drop.count)
    for item in report.unmatched:
        source = "flow" if item.listener in ("netflow", "sflow") else item.listener
        _drops().labels(source, item.reason).inc(item.count)
    return True
