"""Store collector event batches under the assignment that is current at commit."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, field_validator
from sqlalchemy import text

from app.config import settings
from app.services.telemetry_consumer import stop, subscribe

logger = logging.getLogger(__name__)
MAX_RECORDS = 256
MAX_BYTES = 256 * 1024
DELIVERIES = 5
# Retention never keeps more than 90 days. A receipt time outside this window
# comes from a wrong clock and would create chunks that never expire in order.
PAST, FUTURE = timedelta(days=90), timedelta(minutes=10)
MATCH = {"agent": "agent", "vpn": "vpn", "local": "bound"}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_time: AwareDatetime | None = None
    device_time_text: Annotated[str, Field(max_length=128)] | None = None
    drift_seconds: Annotated[int, Field(ge=-(2**31), lt=2**31)] | None = None
    severity: Annotated[int, Field(ge=0, le=7)] | None = None
    facility: Annotated[int, Field(ge=0, le=23)] | None = None
    program: Annotated[str, Field(max_length=2048)] | None = None
    message: Annotated[str, Field(max_length=2048)]
    truncated: bool = False
    attributes: dict = {}

    @field_validator("attributes")
    @classmethod
    def bounded(cls, value):
        # The table measures jsonb text, which spaces its separators.
        if len(json.dumps(value, separators=(", ", ": "), ensure_ascii=False).encode()) > 8192:
            raise ValueError("Attributes too large")
        return value


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    tenant_id: UUID
    binding_id: UUID
    binding_revision: Annotated[int, Field(ge=1, lt=2**63)]
    site_id: UUID | None = None
    device_id: UUID | None = None
    source: Literal["syslog", "trap"]
    source_address: IPv4Address | IPv6Address
    match: Literal["agent", "vpn", "bound"]
    reason: Literal[""] = ""
    received_at: AwareDatetime
    body: Body


class Batch(BaseModel):
    collector: str
    tenant: UUID
    binding: UUID
    revision: int
    source: str
    records: list[Record]


_RECORDS = TypeAdapter(Annotated[list[Record], Field(min_length=1, max_length=MAX_RECORDS)])


def parse(subject: str, data: bytes, now: datetime) -> Batch:
    """Raise ValueError unless every record belongs to the subject's one assignment."""
    parts = subject.split(".")
    if len(parts) != 5 or parts[:2] != ["telemetry", "events"] or len(data) > MAX_BYTES:
        raise ValueError("Invalid event batch")
    tenant, binding = UUID(parts[3]), UUID(parts[4])
    records = _RECORDS.validate_json(data)
    first = records[0]
    for r in records:
        if (
            (r.tenant_id, r.binding_id) != (tenant, binding)
            or (r.binding_revision, r.source) != (first.binding_revision, first.source)
            or not now - PAST <= r.received_at <= now + FUTURE
        ):
            raise ValueError("Invalid event batch")
    return Batch(
        collector=parts[2],
        tenant=tenant,
        binding=binding,
        revision=first.binding_revision,
        source=first.source,
        records=records,
    )


# The row lock makes a concurrent reassignment wait for this transaction, or
# this transaction wait for it. The assignments are then read in a second
# statement: a join in the locking statement would still see the old snapshot.
# The service may lock the table row, not the view.
_LOCK = text("""SELECT FROM telemetry_bindings WHERE id=ANY(CAST(:bindings AS uuid[]))
    ORDER BY id FOR SHARE""")
_ASSIGNED = text("""SELECT id,tenant_id,site_id,device_id,revision,collector,path,protocol,
    host(address) AS address FROM telemetry_active_bindings
    WHERE id=ANY(CAST(:bindings AS uuid[]))""")
# Usage takes the same row size that retention later subtracts.
_INSERT = text("""
    WITH new AS (
        INSERT INTO telemetry_events
            (received_at,id,tenant_id,site_id,device_id,source,match,binding_id,binding_revision,
             device_time,device_time_text,drift_seconds,severity,facility,program,message,
             truncated,attributes,source_address,collector)
        SELECT r.received_at,r.id,r.tenant_id,r.site_id,r.device_id,r.source,r.match,r.binding_id,
             r.binding_revision,e.device_time,e.device_time_text,e.drift_seconds,e.severity,
             e.facility,e.program,COALESCE(n.name,e.message),e.truncated,e.attributes,
             r.source_address,:collector
        FROM jsonb_to_recordset(CAST(:records AS jsonb)) r(
             received_at timestamptz,id uuid,tenant_id uuid,site_id uuid,device_id uuid,source text,
             match text,binding_id uuid,binding_revision bigint,source_address inet,body jsonb)
        CROSS JOIN LATERAL jsonb_to_record(r.body) e(
             device_time timestamptz,device_time_text text,
             drift_seconds integer,severity smallint,facility smallint,program text,message text,
             truncated boolean,attributes jsonb)
        -- A trap the collector could not name takes the name a bundled MIB gives its exact OID.
        LEFT JOIN mib_names n ON r.source='trap' AND e.message='Unknown trap'
            AND n.kind='notification' AND n.oid=e.attributes->>'trap_oid'
        ON CONFLICT DO NOTHING RETURNING telemetry_events.*
    )
    INSERT INTO telemetry_usage AS u (tenant_id,source,day,rows,bytes)
    SELECT tenant_id,source,(received_at AT TIME ZONE 'UTC')::date,count(*),sum(pg_column_size(new))
    FROM new GROUP BY 1,2,3 ORDER BY 1,2,3
    ON CONFLICT (tenant_id,source,day)
    DO UPDATE SET rows=u.rows+excluded.rows,bytes=u.bytes+excluded.bytes
""")
_GAP = text(
    """SELECT public.record_event_gap(:binding,:revision,:source,:start,:stop,:count,:reason)"""
)


async def assignments(session, bindings) -> dict:
    """The current assignments among these, held until the transaction ends."""
    asked = dict(bindings=sorted({str(b) for b in bindings}))
    await session.execute(_LOCK, asked)
    return {b.id: b for b in await session.execute(_ASSIGNED, asked)}


def _agrees(batch: Batch, b) -> bool:
    # Compare, never adopt: a record that disagrees with the assignment is not
    # relabeled to fit it.
    return (
        b is not None
        and (b.tenant_id, b.revision, b.collector, b.protocol)
        == (batch.tenant, batch.revision, batch.collector, batch.source)
        and all(
            (r.site_id, r.device_id, str(r.source_address), r.match)
            == (b.site_id, b.device_id, b.address, MATCH.get(b.path))
            for r in batch.records
        )
    )


async def _store(session, batches: list[Batch]) -> list[Batch]:
    """Store the batches that agree with their assignment and return the others."""
    current = await assignments(session, (b.binding for b in batches))
    agreed, refused = [], []
    for batch in batches:
        (agreed if _agrees(batch, current.get(batch.binding)) else refused).append(batch)
    # An assignment names one collector, so the records of each go in together.
    for collector in sorted({b.collector for b in agreed}):
        records = [r for b in agreed if b.collector == collector for r in b.records]
        await session.execute(
            _INSERT, dict(records=_RECORDS.dump_json(records).decode(), collector=collector)
        )
    return refused


async def _stale(session, refused: list[Batch]) -> None:
    for batch in refused:
        times = [r.received_at for r in batch.records]
        await session.execute(
            _GAP,
            dict(
                binding=batch.binding,
                revision=batch.revision,
                source=batch.source,
                start=min(times),
                stop=max(times),
                count=len(times),
                reason="stale",
            ),
        )


def _describe(msg):
    """What can be said about a batch that could not be read."""
    found = dict(binding=None, revision=None, source=None, count=1)
    try:
        found["binding"] = UUID(msg.subject.rsplit(".", 1)[-1])
        rows = json.loads(msg.data) if len(msg.data) <= MAX_BYTES else None
        found["count"] = max(1, min(len(rows), MAX_RECORDS))
        revision, source = rows[0]["binding_revision"], rows[0]["source"]
        if type(revision) is int and 0 < revision < 2**63 and source in ("syslog", "trap"):
            found.update(revision=revision, source=source)
    except Exception:
        pass
    return found


async def write(session, msg):
    """One message per savepoint. A refused batch is retried, then ends as a gap."""
    now = datetime.now(UTC)
    try:
        batch = parse(msg.subject, msg.data, now)
        async with session.begin_nested():
            refused = await _store(session, [batch])
        await _stale(session, refused)
    except Exception:
        if msg.metadata.num_delivered < DELIVERIES:
            raise
        logger.error("Event batch refused after %d deliveries on %s", DELIVERIES, msg.subject)
        await session.execute(_GAP, dict(_describe(msg), start=now, stop=now, reason="invalid"))
    return None


async def write_many(session, messages):
    """Store queued messages together. One that cannot be read or stored fails them all, and
    the caller then divides them until `write` judges that one alone."""
    now = datetime.now(UTC)
    refused = await _store(session, [parse(m.subject, m.data, now) for m in messages])
    await _stale(session, refused)
    return [None] * len(messages)


async def _run():
    consumer = None
    try:
        while consumer is None:
            try:
                from app.database import AdminAsyncSessionLocal

                consumer = await subscribe(
                    "telemetry.events.main.*.*",
                    "api-telemetry-events",
                    AdminAsyncSessionLocal,
                    write,
                    stream="TELEMETRY_EVENTS",
                    max_deliver=DELIVERIES,
                    standby=True,
                    write_many=write_many,
                    gather=0.25,
                )
            except Exception:
                # Collector control provisions the stream. Wait for it.
                logger.warning("Telemetry event stream unavailable, retrying")
                await asyncio.sleep(10)
        await asyncio.Event().wait()
    finally:
        await stop(consumer)


def start():
    return asyncio.create_task(_run()) if settings.TOD_COLLECTOR else None
