"""Bounded event requests from enrolled agents, forwarded raw to the collector.

The enrollment alone decides the organization and site. Anything of that kind
in the request body is ignored.
"""

import binascii
import hashlib
import json
import zlib
from base64 import b64decode
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, IPvAnyAddress, ValidationError
from sqlalchemy import text

from app.services.event_publisher import _get_nats

MAX_BODY = 512 * 1024  # compressed and decoded, each
MAX_DATAGRAM = 8192
BATCH_RECORDS = 256
BATCH_BYTES = 256 * 1024
Protocol = Literal["syslog", "trap", "flow"]


class Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Record(Lenient):
    id: UUID
    protocol: Protocol
    address: IPvAnyAddress
    at: AwareDatetime
    data: Annotated[str, Field(min_length=4, max_length=10924)]


class Lost(Lenient):
    protocol: Protocol
    reason: Literal["overflow", "overload", "oversize"]
    count: Annotated[int, Field(gt=0, le=2**31 - 1)]


class Report(Lenient):
    id: UUID
    since: AwareDatetime
    until: AwareDatetime
    lost: list[Lost] = Field(default_factory=list, max_length=9)
    unknown: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0


class Envelope(Lenient):
    events: list[Any] = Field(max_length=500)
    report: Report | None = None


def inflate(wire: bytes) -> bytes:
    """One complete gzip member, never more than the decoded limit in memory."""
    stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = stream.decompress(wire, MAX_BODY + 1)
    except zlib.error:
        raise HTTPException(400, "Invalid gzip body") from None
    if len(data) > MAX_BODY or stream.unconsumed_tail:
        raise HTTPException(413, "Batch too large")
    if not stream.eof or stream.unused_data:
        raise HTTPException(400, "Invalid gzip body")
    return data


async def read(request) -> Envelope:
    if request.headers.get("content-encoding") != "gzip":
        raise HTTPException(415, "Send gzip-encoded JSON")
    declared = request.headers.get("content-length", "0")
    if not declared.isdigit() or int(declared) > MAX_BODY:
        raise HTTPException(413, "Batch too large")
    wire = bytearray()
    async for chunk in request.stream():
        wire.extend(chunk)
        if len(wire) > MAX_BODY:
            raise HTTPException(413, "Batch too large")
    try:
        return Envelope.model_validate_json(inflate(bytes(wire)))
    except ValidationError:
        raise HTTPException(422, "Invalid event batch") from None


async def bindings(db, a) -> dict:
    """Active sources for this enrollment. The view rechecks pairing, revocation,
    the owned site, the pinned target and the device address."""
    if a.inventory_site_id is None:
        return {}
    rows = await db.execute(
        text("""SELECT id,revision,device_id,site_id,protocol,host(address) AS address
        FROM telemetry_active_bindings
        WHERE collector='main' AND path='agent' AND listener=:agent
          AND tenant_id=:tenant AND site_id=:site"""),
        dict(agent=str(a.id), tenant=a.tenant_id, site=a.inventory_site_id),
    )
    return {(r.protocol, r.address): r for r in rows}


def attribute(a, bound: dict, rows: list, now: datetime):
    """Group valid records by binding into bounded messages. Count the rest."""
    grouped: dict = {}
    rejected = 0
    for raw in rows:
        try:
            r = Record.model_validate(raw)
            size = len(b64decode(r.data, validate=True))
        except (ValidationError, binascii.Error):
            rejected += 1
            continue
        key = (r.protocol, str(r.address))
        if (
            key not in bound
            or not 0 < size <= MAX_DATAGRAM
            or not now - timedelta(days=7) <= r.at <= now + timedelta(seconds=30)
        ):
            rejected += 1
            continue
        grouped.setdefault(key, []).append(dict(id=str(r.id), at=r.at.isoformat(), data=r.data))

    messages = []
    for (protocol, address), records in grouped.items():
        b = bound[protocol, address]
        head = dict(
            tenant_id=str(a.tenant_id),
            site_id=str(b.site_id),
            device_id=str(b.device_id),
            binding_id=str(b.id),
            revision=b.revision,
            agent_id=str(a.id),
            protocol=protocol,
            address=address,
        )
        subject = f"telemetry.raw.main.{a.tenant_id}.{b.id}"
        budget = BATCH_BYTES - len(json.dumps(head)) - 64
        batch, used = [], 0
        for r in [*records, None]:
            size = len(r["data"]) + 128 if r else 0
            if batch and (r is None or len(batch) == BATCH_RECORDS or used + size > budget):
                data = json.dumps(dict(head, records=batch), separators=(",", ":")).encode()
                identity = hashlib.sha256("".join(x["id"] for x in batch).encode()).hexdigest()
                messages.append((subject, data, f"{b.id}.{b.revision}.{identity}"))
                batch, used = [], 0
            if r:
                batch.append(r)
                used += size
    return messages, rejected


async def record(db, a, report: Report, now: datetime) -> None:
    """Count an agent loss report once. A retry carries the same identity."""
    fresh = await db.scalar(
        text("""UPDATE remote_agents SET event_report=:id,
            event_unknown=least(event_unknown+:unknown,9223372036854775807-2147483647)
        WHERE id=:agent AND event_report IS DISTINCT FROM :id RETURNING id"""),
        dict(agent=a.id, id=report.id, unknown=report.unknown),
    )
    if not fresh or not report.lost:
        return
    stop = min(report.until, now)
    start = max(min(report.since, stop), now - timedelta(days=7))
    await db.execute(
        text("SELECT public.record_agent_gap(:agent,:start,:stop,CAST(:lost AS jsonb))"),
        dict(
            agent=a.id,
            start=start,
            stop=max(stop, start),
            lost=json.dumps([item.model_dump() for item in report.lost]),
        ),
    )


async def publish(messages) -> None:
    """Raises when the broker or a full subject refuses any message."""
    if not messages:
        return
    js = (await _get_nats()).jetstream()
    for subject, data, identity in messages:
        await js.publish(subject, data, timeout=5, headers={"Nats-Msg-Id": identity})
