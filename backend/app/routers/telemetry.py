"""Source health for an organization, retention for its admins, unmatched senders for super admins."""

import re
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address, IPv6Address
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_admin_db, get_db
from app.middleware.rbac import (
    require_human,
    require_scope,
    require_super_admin,
    require_tenant_admin_or_above,
)
from app.middleware.tenant_context import CurrentUser, _check_tenant_access, get_current_user
from app.services import loss
from app.services.audit_service import log_action
from app.services.redaction import redact

# Sessions only. No API key scope covers these routes.
router = APIRouter(tags=["telemetry"], dependencies=[Depends(require_human)])
SOURCES = ("syslog", "trap", "flow")
Source = Literal["syslog", "trap"]
LOGGED = ("syslog", "trap")
Kept = Literal["syslog", "trap", "flow", "check"]
# The local listeners a sender can be assigned on, and what each one carries.
LISTENERS = dict(syslog="syslog", trap="trap", netflow="flow", sflow="flow")
DAYS, BYTES = 30, 2147483648
DAY = timedelta(days=1)
# Stored log text. People at viewer or above, and API keys holding logs:read.
logs = APIRouter(tags=["telemetry"])
WINDOW, AUDIT_EVERY = timedelta(days=90), timedelta(minutes=15)
# Rows one text search may examine. Measured on 10 million rows: see docs/10/collector.md.
SCAN = 100_000
CURSOR = re.compile(r"(\d{1,18})\.([0-9a-f]{32})")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
COLUMNS = """received_at,id,device_id,site_id,source,match,device_time,device_time_text,
    drift_seconds,severity,facility,program,message,truncated,attributes,
    host(source_address) AS source_address"""
# Registration arcs such as "enterprises" say nothing about an unknown OID.
NAMES = text("SELECT oid,name FROM mib_names WHERE oid=ANY(:oids) AND module<>'SNMPv2-SMI'")
# Naming one page is bounded. The deepest bundled name has 11 arcs, so 16 leaves room for
# deeper vendor names and a unit test fails if a bundled name outgrows it. All 659 bundled
# names have 661 distinct prefixes between them. The rest of the page allowance is for the
# index arcs of ordinary traps. An OID past either bound is shown without a name.
ARCS, PREFIXES = 16, 4096


@router.get("/tenants/{tenant_id}/telemetry/sources")
async def sources(
    tenant_id: UUID,
    device_id: UUID | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    service: AsyncSession = Depends(get_admin_db),
):
    await _check_tenant_access(user, tenant_id, db)
    now = datetime.now(UTC)
    # With no device named, a person signed in sees every device's loss.
    p = loss.within(tenant_id, SOURCES, device_id, now - DAY, now, every=True)
    p["today"] = now.date()

    async def rows(sql, **more):
        return (await db.execute(text(sql), dict(p, **more))).all()

    try:
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        bound = dict(
            await rows("""SELECT protocol,count(*) FROM telemetry_bindings
            WHERE tenant_id=:t AND enabled AND protocol=ANY(:sources) GROUP BY 1""")
        )
        # Daily usage answers the counts without reading event rows.
        usage = {
            r.source: r
            for r in await rows("""SELECT source,sum(bytes) AS bytes,max(day) AS latest,
                coalesce(sum(rows) FILTER (WHERE day=:today),0) AS today,
                coalesce(sum(rows) FILTER (WHERE day=:today-1),0) AS yesterday
            FROM telemetry_usage WHERE tenant_id=:t AND source=ANY(:sources) GROUP BY 1""")
        }
        kept = {
            r.source: r
            for r in await rows("""SELECT source,days,max_bytes FROM telemetry_retention
            WHERE tenant_id=:t AND source=ANY(:sources)""")
        }
        lost = dict(
            await rows(
                f"SELECT stream,sum(dropped_samples) FROM ingest_gaps WHERE {loss.WHERE} GROUP BY 1"
            )
        )
        gaps = await loss.gaps(db, p)
        items = []
        for source in SOURCES:
            u, last = usage.get(source), None
            if u:
                start = datetime.combine(u.latest, datetime.min.time(), UTC)
                found = await rows(
                    """SELECT max(last_seen) FROM flow_exporters
                    WHERE tenant_id=:t AND 'flow'=:source AND minute>=:start AND minute<:stop
                    HAVING max(last_seen) IS NOT NULL"""
                    if source == "flow"
                    else """SELECT received_at FROM telemetry_events
                    WHERE tenant_id=:t AND source=:source AND received_at>=:start
                      AND received_at<:stop ORDER BY received_at DESC LIMIT 1""",
                    source=source,
                    start=start,
                    stop=start + DAY,
                )
                last = found[0][0] if found else None
            n = bound.get(source, 0) if settings.TOD_COLLECTOR else 0
            items.append(
                dict(
                    source=source,
                    state="not_configured"
                    if not n
                    else "receiving"
                    if last and last >= now - DAY
                    else "listening",
                    bindings=n,
                    last_event=last,
                    events_today=u.today if u else 0,
                    events_yesterday=u.yesterday if u else 0,
                    dropped_24h=lost.get(source, 0),
                    storage_bytes=u.bytes if u else 0,
                    storage_limit=kept[source].max_bytes if source in kept else BYTES,
                    retention_days=kept[source].days if source in kept else DAYS,
                )
            )
    except DBAPIError as e:
        if getattr(e.orig, "sqlstate", None) != "57014":
            raise
        raise HTTPException(503, "Source health took too long.", headers={"Retry-After": "30"})
    seen = await service.scalar(
        text("SELECT last_seen FROM collector_health WHERE collector='main'")
    )
    return dict(
        items=items,
        next=None,
        gaps=gaps,
        as_of=now,
        collector_enabled=settings.TOD_COLLECTOR,
        collector_seen=seen if settings.TOD_COLLECTOR else None,
    )


class Retention(BaseModel):
    days: int = Field(ge=1, le=90)
    confirm: bool = False


@router.put("/tenants/{tenant_id}/telemetry/retention/{source}")
async def retain(
    tenant_id: UUID,
    source: Kept,
    body: Retention,
    user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    p = dict(t=tenant_id, source=source, days=body.days)
    previous = (
        await db.scalar(
            text("SELECT days FROM telemetry_retention WHERE tenant_id=:t AND source=:source"), p
        )
        or DAYS
    )
    before = datetime.now(UTC).date() - timedelta(days=body.days)
    if body.days < previous and not body.confirm:
        # Whole stored days older than the new period. The hourly sweep removes them.
        n = await db.scalar(
            text("""SELECT coalesce(sum(rows),0) FROM telemetry_usage
            WHERE tenant_id=:t AND source=:source AND day<:before"""),
            dict(p, before=before),
        )
        if n:
            raise HTTPException(
                409,
                dict(
                    message="A shorter period deletes stored events. Confirm to continue.",
                    rows=int(n),
                    before=before.isoformat(),
                ),
            )
    await db.execute(
        text("""INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,:source,:days)
        ON CONFLICT (tenant_id,source) DO UPDATE SET days=excluded.days"""),
        p,
    )
    await log_action(
        db,
        tenant_id,
        user.user_id,
        "telemetry_retention_changed",
        "telemetry_retention",
        source,
        details=dict(days=body.days, previous=previous),
        transactional=True,
    )
    return dict(source=source, days=body.days)


@router.get("/telemetry/unmatched")
async def unmatched(
    tenant_id: UUID | None = None,
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_admin_db),
):
    """Senders no assignment covers, and one organization's assignments or the newest of all.

    Address and counts only, never packet text. A sender that was assigned after its packets
    were counted is settled and left out.
    """
    items = await db.execute(
        text("""SELECT host(address) AS address,listener,reason,count,first_seen,last_seen
        FROM telemetry_unmatched u WHERE NOT EXISTS (SELECT FROM telemetry_bindings b
            WHERE b.enabled AND b.path='local' AND b.address=u.address AND b.listener=u.listener)
        ORDER BY last_seen DESC,address,listener LIMIT 200""")
    )
    bound = await db.execute(
        text("""SELECT id,tenant_id,device_id,listener,host(address) AS address,created_at
        FROM telemetry_bindings
        WHERE path='local' AND (CAST(:tenant AS uuid) IS NULL OR tenant_id=CAST(:tenant AS uuid))
        ORDER BY created_at DESC,id LIMIT CASE WHEN CAST(:tenant AS uuid) IS NULL THEN 200 ELSE 5000 END"""),
        dict(tenant=tenant_id),
    )
    return dict(
        items=[dict(r) for r in items.mappings()],
        bindings=[dict(r) for r in bound.mappings()],
        next=None,
        gaps=[],
        as_of=datetime.now(UTC),
    )


BROADCAST = IPv4Address("255.255.255.255")


class Binding(BaseModel):
    tenant_id: UUID
    device_id: UUID
    listener: Literal["syslog", "trap", "netflow", "sflow"]
    address: IPv4Address | IPv6Address

    @field_validator("address")
    @classmethod
    def sender(cls, value):
        # Exactly what the collector refuses in an assignment. It refuses every
        # organization's assignments together when one of them holds such an address.
        zoned = getattr(value, "scope_id", None) is not None
        ip = getattr(value, "ipv4_mapped", None) or value
        if (
            zoned
            or ip.is_unspecified
            or ip.is_loopback
            or ip.is_multicast
            or ip.is_link_local
            or ip == BROADCAST
        ):
            raise ValueError(
                "Enter the address of one sender. Unspecified, loopback, link-local, "
                "multicast, broadcast and zoned addresses cannot be assigned."
            )
        return value


@router.post("/telemetry/bindings", status_code=201)
async def bind(
    body: Binding,
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_admin_db),
):
    """Attribute one sender on the local listener to one device. An explicit decision."""
    p = dict(
        t=body.tenant_id, device=body.device_id, listener=body.listener, address=str(body.address)
    )
    owned = (
        await db.execute(
            text("SELECT site_id FROM devices WHERE tenant_id=:t AND id=:device FOR SHARE"), p
        )
    ).first()
    if not owned:
        raise HTTPException(404, "Device not found")
    try:
        async with db.begin_nested():
            uid = await db.scalar(
                text("""INSERT INTO telemetry_bindings
                (tenant_id,site_id,device_id,collector,path,listener,protocol,address,enabled,created_by)
                VALUES(:t,:site,:device,'main','local',CAST(:listener AS text),CAST(:protocol AS text),
                    CAST(:address AS inet),true,:by)
                RETURNING id"""),
                dict(p, site=owned.site_id, by=user.user_id, protocol=LISTENERS[body.listener]),
            )
    except IntegrityError:
        raise HTTPException(409, "This sender is already assigned on this listener.")
    await db.execute(
        text(
            "DELETE FROM telemetry_unmatched WHERE address=CAST(:address AS inet) AND listener=:listener"
        ),
        p,
    )
    await log_action(
        db,
        body.tenant_id,
        user.user_id,
        "telemetry_binding_created",
        "telemetry_binding",
        str(uid),
        device_id=body.device_id,
        details=dict(address=p["address"], listener=body.listener),
        transactional=True,
    )
    return dict(id=uid)


@router.delete("/telemetry/bindings/{binding_id}", status_code=204)
async def unbind(
    binding_id: UUID,
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_admin_db),
):
    gone = (
        await db.execute(
            text("""DELETE FROM telemetry_bindings WHERE id=:id AND path='local'
            RETURNING tenant_id,device_id,host(address) AS address,listener"""),
            dict(id=binding_id),
        )
    ).first()
    if not gone:
        raise HTTPException(404, "Assignment not found")
    await log_action(
        db,
        gone.tenant_id,
        user.user_id,
        "telemetry_binding_removed",
        "telemetry_binding",
        str(binding_id),
        device_id=gone.device_id,
        details=dict(address=gone.address, listener=gone.listener),
        transactional=True,
    )
    return Response(status_code=204)


def _redacted(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    return value


async def _oid_names(db: AsyncSession, items: list[dict]) -> None:
    """Give each trap the bundled MIB name of its OIDs, by longest prefix."""
    wanted: dict[int, set[str]] = {}
    for n, item in enumerate(items):
        if item["source"] == "trap":
            a = item["attributes"]
            found = [a.get("trap_oid")] + [v[0] for v in a.get("varbinds") or [] if v]
            wanted[n] = {o for o in found if isinstance(o, str) and len(o) <= 512}
    # Each distinct OID once, in page order, so the allowance goes to the top of the page.
    heads: dict[str, list[str]] = {}
    prefixes: set[str] = set()
    for n in wanted:
        for oid in sorted(wanted[n]):
            if oid in heads:
                continue
            arcs = oid.split(".", ARCS)[:ARCS]
            mine = [".".join(arcs[:i]) for i in range(len(arcs), 0, -1)]
            # All of an OID's prefixes or none: half of them could give a less exact name.
            if len(prefixes) + sum(p not in prefixes for p in mine) <= PREFIXES:
                prefixes.update(mine)
                heads[oid] = mine
    if not prefixes:
        return
    known = dict((await db.execute(NAMES, dict(oids=sorted(prefixes)))).all())
    for n, oids in wanted.items():
        names = {}
        for oid in sorted(oids):
            for prefix in heads.get(oid, ()):
                if name := known.get(prefix):
                    names[oid] = name + oid[len(prefix) :]
                    break
        items[n]["oid_names"] = names


ORDER = "ORDER BY received_at DESC,id DESC"


def bounded_search(where: list[str]) -> str:
    """Text search over the newest :scan candidate rows, with the place it stopped.

    Keep matches and the last candidate in one pass. If the extra match fills the page,
    the caller resumes after the last displayed match instead of the scan edge.
    """
    return f"""WITH page AS MATERIALIZED (
            SELECT * FROM (
                SELECT *,row_number() OVER ({ORDER}) AS position,
                       message ILIKE :pattern ESCAPE '\\' AS matched
                FROM telemetry_events WHERE {" AND ".join(where)} {ORDER} LIMIT :scan
            ) c WHERE matched OR position=:scan {ORDER} LIMIT :limit),
        edge AS (SELECT received_at AS edge_at,id AS edge_id FROM page
            WHERE position=:scan AND (SELECT count(*) FROM page WHERE matched)<:limit),
        m AS (SELECT {COLUMNS} FROM page WHERE matched)
        SELECT edge.*,m.* FROM (SELECT 1) one LEFT JOIN edge ON true LEFT JOIN m ON true
        ORDER BY m.received_at DESC,m.id DESC"""


@logs.get("/tenants/{tenant_id}/telemetry/events", dependencies=[require_scope("logs:read")])
async def events(
    tenant_id: UUID,
    start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    stop: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    device_id: UUID | None = None,
    site_id: UUID | None = None,
    source: Source | None = None,
    severity_max: Annotated[int | None, Query(ge=0, le=7)] = None,
    facility: Annotated[int | None, Query(ge=0, le=23)] = None,
    program: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    search: Annotated[str | None, Query(alias="text", min_length=2, max_length=80)] = None,
    match: Literal["agent", "vpn", "bound"] | None = None,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    redacted: bool = False,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    now = datetime.now(UTC)
    stop = stop or now
    start = start or stop - DAY
    if not start < stop <= start + WINDOW:
        raise HTTPException(422, "Choose a time range of up to 90 days.")
    where = ["tenant_id=:t", "received_at>=:start", "received_at<=:stop"]
    p: dict = dict(t=tenant_id, start=start, stop=stop, limit=limit + 1)
    if cursor:
        if not (at := CURSOR.fullmatch(cursor)):
            raise HTTPException(422, "Invalid cursor.")
        where.append("(received_at,id)<(:before,:last)")
        p |= dict(before=EPOCH + timedelta(microseconds=int(at[1])), last=UUID(at[2]))
    for column, value in (
        ("device_id", device_id),
        ("site_id", site_id),
        ("source", source),
        ("facility", facility),
        ("program", program),
        ("match", match),
    ):
        if value is not None:
            where.append(f"{column}=:{column}")
            p[column] = value
    if severity_max is not None:
        where.append("severity<=:severity")
        p["severity"] = severity_max
    sql = f"SELECT {COLUMNS} FROM telemetry_events WHERE {' AND '.join(where)} {ORDER} LIMIT :limit"
    if search:
        # A literal substring: the pattern characters are escaped, never interpreted.
        p |= dict(pattern="%" + re.sub(r"([\\%_])", r"\\\1", search) + "%", scan=SCAN)
        sql = bounded_search(where)
    try:
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        found = [dict(r._mapping) for r in (await db.execute(text(sql), p)).all()]
        edge = None
        if search:
            first = found[0]
            if first["edge_id"]:
                edge = dict(received_at=first["edge_at"], id=first["edge_id"])
            found = [
                {k: v for k, v in r.items() if k not in ("edge_at", "edge_id")}
                for r in found
                if r["id"]
            ]
        items = found[:limit]
        if redacted:
            # For callers that pass text on. Applied after the search, to every text value.
            for item in items:
                item["message"] = redact(item["message"])
                item["attributes"] = _redacted(item["attributes"])
        await _oid_names(db, items)
        # Loss in the same range, for the same device and source: its own and the
        # organization's. Without a device, the organization's only.
        kinds = [source] if source else LOGGED
        gaps = await loss.gaps(db, loss.within(tenant_id, kinds, device_id, start, stop))
        recent = await db.scalar(
            text("""SELECT 1 FROM audit_logs WHERE tenant_id=:t AND user_id=:u
                AND action='telemetry_events_read' AND created_at>:since LIMIT 1"""),
            dict(t=tenant_id, u=user.user_id, since=now - AUDIT_EVERY),
        )
    except DBAPIError as e:
        if getattr(e.orig, "sqlstate", None) != "57014":
            raise
        raise HTTPException(503, "The search took too long.", headers={"Retry-After": "30"})
    if not recent:
        # Who read log text and when. Never what they searched for.
        await log_action(
            db,
            tenant_id,
            user.user_id,
            "telemetry_events_read",
            "telemetry_events",
            transactional=True,
        )
    # More matches than the page holds, or rows a bounded search has not examined yet.
    last = items[-1] if len(found) > limit else edge
    return dict(
        items=items,
        next=f"{(last['received_at'] - EPOCH) // timedelta(microseconds=1)}.{last['id'].hex}"
        if last
        else None,
        searched_to=last["received_at"] if last else start,
        gaps=gaps,
        as_of=now,
        **({"redacted": True} if redacted else {}),
    )
