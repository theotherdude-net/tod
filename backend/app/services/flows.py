"""Store collector flow minutes under the assignment that is current at commit."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import text

from app.config import settings
from app.services.telemetry_consumer import stop, subscribe
from app.services.telemetry_events import _GAP, MAX_BYTES, MAX_RECORDS, assignments

logger = logging.getLogger(__name__)
DELIVERIES = 5
# The collector places a flow at most two hours back and holds a minute for
# 90 seconds. Anything older or later comes from a wrong clock.
PAST, FUTURE = timedelta(days=1), timedelta(minutes=10)
Count = Annotated[int, Field(ge=0, lt=2**63)]
Interface = Annotated[int, Field(ge=0, lt=2**32)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Row(Strict):
    in_if: Interface
    out_if: Interface
    src: IPv4Address | IPv6Address | None
    dst: IPv4Address | IPv6Address | None
    proto: Annotated[int, Field(ge=0, le=255)]
    service_port: Annotated[int, Field(ge=0, le=65535)]
    app: Annotated[str, Field(max_length=64)] = ""
    app_source: Literal["", "port", "exporter"] = ""
    bytes: Count
    packets: Count
    bytes_estimated: Count | None = None
    time_estimated: bool = False


class Exporter(Strict):
    version: Literal["", "netflow5", "netflow9", "ipfix", "sflow5"]
    rate: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None
    rate_source: Literal["", "exporter", "operator", "unsampled"] = ""
    last_seen: AwareDatetime
    missing_packets: Count = 0
    missing_flows: Count = 0
    awaiting_template: Count = 0
    unusable: Count = 0
    datagrams: Count = 0


class Batch(Strict):
    id: UUID
    seq: Annotated[int, Field(ge=0, le=1000)]
    tenant_id: UUID
    binding_id: UUID
    binding_revision: Annotated[int, Field(ge=1, lt=2**63)]
    site_id: UUID | None = None
    device_id: UUID
    minute: AwareDatetime
    rows: Annotated[list[Row], Field(max_length=MAX_RECORDS)]
    exporter: Exporter | None = None


_BATCHES = TypeAdapter(list[Batch])


def parse(subject: str, data: bytes, now: datetime) -> tuple[str, Batch]:
    """Raise ValueError unless the batch belongs to the subject's one assignment."""
    parts = subject.split(".")
    if len(parts) != 5 or parts[:2] != ["telemetry", "flows"] or len(data) > MAX_BYTES:
        raise ValueError("Invalid flow batch")
    batch = Batch.model_validate_json(data)
    times = [batch.minute] + ([batch.exporter.last_seen] if batch.exporter else [])
    if (
        (batch.tenant_id, batch.binding_id) != (UUID(parts[3]), UUID(parts[4]))
        or batch.minute.second
        or batch.minute.microsecond
        or batch.seq + len(batch.rows) > 1001
        or not (batch.rows or batch.exporter)
        or any((r.src is None) != (r.dst is None) for r in batch.rows)
        or not all(now - PAST <= t <= now + FUTURE for t in times)
    ):
        raise ValueError("Invalid flow batch")
    return parts[2], batch


# Usage takes the same row size that retention later subtracts.
_INSERT = text("""
    WITH new AS (
        INSERT INTO flow_minutes
            (minute,batch_id,seq,tenant_id,site_id,device_id,binding_id,binding_revision,
             in_if,out_if,src,dst,proto,service_port,app,app_source,bytes,packets,
             bytes_estimated,time_estimated)
        SELECT b.minute,b.id,b.seq+a.n-1,b.tenant_id,b.site_id,b.device_id,b.binding_id,
             b.binding_revision,r.in_if,r.out_if,r.src,r.dst,r.proto,r.service_port,r.app,
             r.app_source,r.bytes,r.packets,r.bytes_estimated,r.time_estimated
        FROM jsonb_to_recordset(CAST(:batches AS jsonb)) b(
             minute timestamptz,id uuid,seq integer,tenant_id uuid,site_id uuid,device_id uuid,
             binding_id uuid,binding_revision bigint,rows jsonb),
          jsonb_array_elements(b.rows) WITH ORDINALITY a(item,n),
          jsonb_to_record(a.item) r(
             in_if bigint,out_if bigint,src inet,dst inet,proto smallint,service_port integer,
             app text,app_source text,bytes bigint,packets bigint,bytes_estimated bigint,
             time_estimated boolean)
        ON CONFLICT DO NOTHING RETURNING flow_minutes.*
    )
    INSERT INTO telemetry_usage AS u (tenant_id,source,day,rows,bytes)
    SELECT tenant_id,'flow',(minute AT TIME ZONE 'UTC')::date,count(*),sum(pg_column_size(new))
    FROM new GROUP BY 1,3 ORDER BY 1,3
    ON CONFLICT (tenant_id,source,day)
    DO UPDATE SET rows=u.rows+excluded.rows,bytes=u.bytes+excluded.bytes
""")
# Counts are what the collector saw since its last report, so a report is
# applied once: a redelivery or an older report carries no later last_seen.
_EXPORTER = text("""
    INSERT INTO flow_exporters AS e (tenant_id,device_id,minute,version,rate,rate_source,last_seen,
        missing_packets,missing_flows,awaiting_template,unusable,datagrams)
    VALUES(:tenant,:device,:minute,:version,:rate,:rate_source,:last_seen,
        :missing_packets,:missing_flows,:awaiting_template,:unusable,:datagrams)
    ON CONFLICT (tenant_id,device_id,minute) DO UPDATE SET
        version=excluded.version,rate=excluded.rate,rate_source=excluded.rate_source,
        last_seen=excluded.last_seen,
        missing_packets=e.missing_packets+excluded.missing_packets,
        missing_flows=e.missing_flows+excluded.missing_flows,
        awaiting_template=e.awaiting_template+excluded.awaiting_template,
        unusable=e.unusable+excluded.unusable,datagrams=e.datagrams+excluded.datagrams
    WHERE excluded.last_seen > e.last_seen
""")


def _agrees(collector: str, batch: Batch, b) -> bool:
    # Compare, never adopt: a batch that disagrees with the assignment is not
    # relabeled to fit it.
    return b is not None and (
        b.tenant_id,
        b.revision,
        b.collector,
        b.protocol,
        b.site_id,
        b.device_id,
    ) == (
        batch.tenant_id,
        batch.binding_revision,
        collector,
        "flow",
        batch.site_id,
        batch.device_id,
    )


async def _store(session, batches: list[tuple[str, Batch]]) -> list[Batch]:
    """Store the batches that agree with their assignment and return the others."""
    current = await assignments(session, (b.binding_id for _, b in batches))
    agreed, refused = [], []
    for collector, batch in batches:
        found = _agrees(collector, batch, current.get(batch.binding_id))
        (agreed if found else refused).append(batch)
    if any(b.rows for b in agreed):
        await session.execute(_INSERT, dict(batches=_BATCHES.dump_json(agreed).decode()))
    reports = [
        dict(b.exporter.model_dump(), tenant=b.tenant_id, device=b.device_id, minute=b.minute)
        for b in agreed
        if b.exporter
    ]
    if reports:
        await session.execute(_EXPORTER, reports)
    return refused


async def _stale(session, refused: list[Batch]) -> None:
    for batch in refused:
        await session.execute(
            _GAP,
            dict(
                binding=batch.binding_id,
                revision=batch.binding_revision,
                source="flow",
                start=batch.minute,
                stop=batch.minute + timedelta(minutes=1),
                count=max(1, len(batch.rows)),
                reason="stale",
            ),
        )


def _describe(msg):
    """What can be said about a batch that could not be read."""
    found = dict(binding=None, revision=None, source=None, count=1)
    try:
        found["binding"] = UUID(msg.subject.rsplit(".", 1)[-1])
        body = json.loads(msg.data) if len(msg.data) <= MAX_BYTES else None
        found["count"] = max(1, min(len(body["rows"]), MAX_RECORDS))
        revision = body["binding_revision"]
        if type(revision) is int and 0 < revision < 2**63:
            found.update(revision=revision, source="flow")
    except Exception:
        pass
    return found


async def write(session, msg):
    """One message per savepoint. A refused batch is retried, then ends as a gap."""
    now = datetime.now(UTC)
    try:
        collector, batch = parse(msg.subject, msg.data, now)
        async with session.begin_nested():
            refused = await _store(session, [(collector, batch)])
        await _stale(session, refused)
    except Exception:
        if msg.metadata.num_delivered < DELIVERIES:
            raise
        logger.error("Flow batch refused after %d deliveries on %s", DELIVERIES, msg.subject)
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
                    "telemetry.flows.main.*.*",
                    "api-telemetry-flows",
                    AdminAsyncSessionLocal,
                    write,
                    stream="TELEMETRY_FLOWS",
                    max_deliver=DELIVERIES,
                    standby=True,
                    write_many=write_many,
                    gather=0.25,
                )
            except Exception:
                # Collector control provisions the stream. Wait for it.
                logger.warning("Flow stream unavailable, retrying")
                await asyncio.sleep(10)
        await asyncio.Event().wait()
    finally:
        await stop(consumer)


def start():
    return asyncio.create_task(_run()) if settings.TOD_COLLECTOR else None


GROUPS = dict(
    source=("src", "host(src) AS src"),
    destination=("dst", "host(dst) AS dst"),
    conversation=(
        "src,dst,proto,service_port",
        "host(src) AS src,host(dst) AS dst,proto,service_port",
    ),
    application=("app,app_source,proto,service_port", "app,app_source,proto,service_port"),
)
# An estimate exists only when every row in the group has one.
_SUMS = """sum(bytes)::bigint AS bytes,sum(packets)::bigint AS packets,
    CASE WHEN count(*)=count(bytes_estimated) THEN sum(bytes_estimated)::bigint END AS bytes_estimated,
    bool_or(time_estimated) AS time_estimated"""
# The newest statement in the window says how the exporter sends. Loss is
# summed over the window that was asked for, never over the exporter's lifetime.
# As with a group, an estimated total exists only when every row it adds up has one.
_COVERAGE = """SELECT m.*,e.*,l.version,l.rate,l.rate_source
    FROM (SELECT min(minute) AS first,max(minute) AS last,
            coalesce(sum(bytes),0)::bigint AS total_bytes,
            coalesce(sum(bytes) FILTER (WHERE src IS NULL),0)::bigint AS other_bytes,
            CASE WHEN count(*)>0 AND count(*)=count(bytes_estimated)
              THEN sum(bytes_estimated)::bigint END AS total_bytes_estimated,
            CASE WHEN count(*)>0 AND count(*) FILTER (WHERE src IS NULL)
                =count(bytes_estimated) FILTER (WHERE src IS NULL)
              THEN coalesce(sum(bytes_estimated) FILTER (WHERE src IS NULL),0)::bigint
              END AS other_bytes_estimated
          FROM flow_minutes WHERE {where}) m,
         (SELECT max(last_seen) AS last_seen,count(*) AS reports,
            coalesce(sum(missing_packets),0)::bigint AS missing_packets,
            coalesce(sum(missing_flows),0)::bigint AS missing_flows,
            coalesce(sum(awaiting_template),0)::bigint AS awaiting_template,
            coalesce(sum(unusable),0)::bigint AS unusable,
            coalesce(sum(datagrams),0)::bigint AS datagrams
          FROM flow_exporters WHERE {heard}) e
    LEFT JOIN LATERAL (SELECT version,rate,rate_source FROM flow_exporters
          WHERE {heard} ORDER BY minute DESC LIMIT 1) l ON true
    WHERE e.reports>0 OR m.first IS NOT NULL"""
UNLINKED = "Interface names are not linked to flow interface numbers."
LATER = "This interface number was linked to its name after the window began."
FEW = "Too few interface counter readings in this window."
RESTARTED = "The interface counter restarted in this window."
# A minute is stored about two and a half minutes after it ends. Newer minutes are not compared.
SETTLED = timedelta(minutes=4)
_COUNTED = """SELECT min(time) AS first,max(time) AS last,coalesce(sum(rx+tx),0) AS bytes,
        coalesce(bool_or(rx<0 OR tx<0),false) AS restarted
    FROM (SELECT time,rx_bytes-lag(rx_bytes) OVER w AS rx,tx_bytes-lag(tx_bytes) OVER w AS tx
          FROM interface_metrics WHERE tenant_id=:t AND device_id=:device AND interface=:name
            AND time>=:start AND time<:settled WINDOW w AS (ORDER BY time)) c"""
# Bytes that came in through the interface and bytes that left through it, as its counters count.
_THROUGH = """SELECT coalesce(sum(coalesce(bytes_estimated,bytes)) FILTER (WHERE in_if=:interface),0)
        + coalesce(sum(coalesce(bytes_estimated,bytes)) FILTER (WHERE out_if=:interface),0)
    FROM flow_minutes WHERE tenant_id=:t AND device_id=:device
        AND minute>=date_trunc('minute',CAST(:first AS timestamptz))
        AND minute<date_trunc('minute',CAST(:last AS timestamptz))
        AND (in_if=:interface OR out_if=:interface)"""


async def _link(db, p, name):
    """The link for a number or a name, and why it cannot be used for this window."""
    link = (
        await db.execute(
            text(f"""SELECT if_index,name,since FROM flow_interfaces
                WHERE tenant_id=:t AND device_id=:device
                  AND {"if_index=:interface" if name is None else "name=:name"}
                ORDER BY since DESC LIMIT 1"""),
            dict(p, name=name),
        )
    ).first()
    if not link:
        return None, UNLINKED
    # The number may have belonged to another interface when the window began.
    return (link, None) if link.since <= p["start"] else (None, LATER)


async def _compare(db, p, link):
    """Flow bytes over counter bytes for a linked interface, or why there is no ratio."""
    p = dict(p, name=link.name, settled=min(p["stop"], datetime.now(UTC) - SETTLED))
    counted = (await db.execute(text(_COUNTED), p)).one()
    if counted.restarted:
        return None, RESTARTED
    if (
        not counted.first
        or counted.last - counted.first < timedelta(minutes=5)
        or not counted.bytes
    ):
        return None, FEW
    through = await db.scalar(text(_THROUGH), dict(p, first=counted.first, last=counted.last))
    return round(float(through) / float(counted.bytes), 3), None


async def top(db, tenant, start, stop, device, interface, by, limit, name=None):
    """The largest groups in one exporter's window, or each exporter's total without a device."""
    where = ["tenant_id=:t", "minute>=:start", "minute<:stop"]
    p = dict(t=tenant, start=start, stop=stop, limit=limit, device=device, interface=interface)
    await db.execute(text("SET LOCAL statement_timeout='5s'"))
    link, reason = None, UNLINKED
    if device is not None and (interface is not None or name is not None):
        link, reason = await _link(db, p, name)
        if name is not None:
            # A name that cannot be tied to a number for this window filters nothing.
            interface = p["interface"] = link.if_index if link else None
    if interface is not None:
        where.append("(in_if=:interface OR out_if=:interface)")
    if device is None:
        # Two exporters on one path report the same traffic. Never add them together.
        keys = columns = "device_id"
    else:
        where.append("device_id=:device")
        keys, columns = GROUPS[by]
    scope = " AND ".join(where)
    named = "" if device is None else " AND src IS NOT NULL"
    items = (
        await db.execute(
            text(f"""SELECT {columns},{_SUMS} FROM flow_minutes WHERE {scope}{named}
                GROUP BY {keys} ORDER BY bytes DESC,{keys} LIMIT :limit"""),
            p,
        )
    ).all()
    coverage = None
    if device is not None:
        heard = "tenant_id=:t AND device_id=:device AND minute>=:start AND minute<:stop"
        found = (await db.execute(text(_COVERAGE.format(where=scope, heard=heard)), p)).first()
        if found:
            coverage = dict(found._mapping, exporter=device)
            del coverage["reports"]
            ratio = None
            if link:
                ratio, reason = await _compare(db, p, link)
            coverage["interface"] = (
                None if interface is None else dict(index=interface, name=link and link.name)
            )
            coverage["compared_with_interface_counter"] = dict(ratio=ratio, reason=reason)
    return dict(items=[dict(r._mapping) for r in items], coverage=coverage)
