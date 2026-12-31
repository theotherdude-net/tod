"""Tenant-admin enrollment, agent health and fixed read-only collection tasks."""

import asyncio
from datetime import UTC, datetime, timedelta
import hashlib
import json
import logging
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, StringConstraints
from pydantic import field_validator
from typing import Annotated, Literal
from sqlalchemy import text

from app.database import AdminAsyncSessionLocal, AsyncSessionLocal, set_tenant_context
from app.integrations.observations import save, read
from app.middleware.rbac import require_tenant_admin_or_above
from app.middleware.tenant_context import CurrentUser
from app.middleware.rate_limit import limiter
from app.config import settings
from app.services import agent_events, check_results
from app.services.audit_service import log_action
from app.services.checks import PER_AGENT
from .remote_checks import Name, Result

logger = logging.getLogger(__name__)
router = APIRouter(tags=["remote agents"])
ROOT = "/tenants/{tenant_id}/agents"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Tasks(Strict):
    checks: list[Name] = Field(default_factory=list, max_length=100)
    devices: list[UUID] = Field(default_factory=list, max_length=100)
    # Inventory site for received telemetry. Omitted keeps it, null clears it.
    site: UUID | None = None


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Registration(Tasks):
    label: Label
    interval: int = Field(default=60, ge=30, le=3600)


class Pair(Strict):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Heartbeat(Strict):
    queued: int = Field(ge=0, le=4_000_000)
    dropped: int = Field(ge=0, le=2147483647)
    version: Name
    # Kinds of service check the agent can run where it is. Agents before version 10 send none.
    capabilities: list[Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,16}$")]] | None = Field(
        default=None, max_length=12
    )


class Counter(Strict):
    name: Name
    rx: int = Field(ge=0, le=2**63 - 1)
    tx: int = Field(ge=0, le=2**63 - 1)


class Reading(Strict):
    device: UUID
    address: str = Field(max_length=64)
    at: AwareDatetime
    uptime_ticks: int | None = Field(None, ge=0, le=4294967295)
    interfaces: list[Counter] = Field(default_factory=list, max_length=32)


class Probe(Strict):
    """One service check result. The organization and the place are the agent's own, never sent."""

    check_id: UUID
    at: AwareDatetime
    state: Literal["ok", "fail", "error", "unsupported"]
    latency_ms: float | None = Field(default=None, ge=0)
    loss_pct: float | None = Field(default=None, ge=0, le=100)
    detail: dict = Field(default_factory=dict)

    @field_validator("detail")
    @classmethod
    def small(cls, detail):
        """A detail far over the stored size becomes the note before the store examines it."""
        return detail if len(json.dumps(detail)) <= 8192 else check_results.UNSTORABLE


class Delivery(Strict):
    readings: list[Reading] = Field(default_factory=list, max_length=3)
    checks: list[Result] = Field(default_factory=list, max_length=3)
    probes: list[Probe] = Field(default_factory=list, max_length=3)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def auth(request):
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme != "Agent" or not 32 <= len(value) <= 128:
        raise HTTPException(401, "Invalid agent")
    return digest(value)


def admin(tenant_id: UUID, user: CurrentUser = Depends(require_tenant_admin_or_above)):
    if not user.is_super_admin and user.tenant_id != tenant_id:
        raise HTTPException(403, "Access denied")
    return user


def scope(a):
    return dict(tenant=a.tenant_id, site=a.site_id, binding=a.id, provider="agent")


async def targets(db, t, body):
    if len(set(body.checks)) != len(body.checks):
        raise HTTPException(422, "Choose unique check names.")
    rows = await db.execute(
        text(
            "SELECT id,ip_address,hostname FROM devices WHERE tenant_id=:t AND id=ANY(CAST(:ids AS uuid[]))"
        ),
        dict(t=t, ids=body.devices),
    )
    result = {str(r.id): r.ip_address for r in rows}
    if len(result) != len(body.devices):
        raise HTTPException(422, "Choose devices from this organization.")
    return json.dumps(result)


async def inventory_site(db, t, site):
    """Only a site this organization owns. Never derived from an address."""
    if site is None:
        return None
    if not await db.scalar(
        text("SELECT id FROM sites WHERE tenant_id=:t AND id=:site"), dict(t=t, site=site)
    ):
        raise HTTPException(422, "Choose a site from this organization.")
    return site


@router.post(ROOT)
@limiter.limit("10/minute")
async def register(
    request: Request, response: Response, tenant_id: UUID, body: Registration, user=Depends(admin)
):
    code = secrets.token_urlsafe(32)
    async with AdminAsyncSessionLocal.begin() as db:
        uid = await db.scalar(
            text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,checks,targets,pairing_digest,inventory_site_id)
        VALUES(:t,:label,:period,CAST(:checks AS jsonb),CAST(:targets AS jsonb),:pair,:site) RETURNING id"""),
            dict(
                t=tenant_id,
                site=await inventory_site(db, tenant_id, body.site),
                label=body.label,
                period=body.interval,
                checks=json.dumps(body.checks),
                targets=await targets(db, tenant_id, body),
                pair=digest(code),
            ),
        )
        await log_action(
            db,
            tenant_id,
            user.user_id,
            "agent_registered",
            resource_id=str(uid),
            transactional=True,
        )
    response.headers["Cache-Control"] = "no-store"
    return dict(id=uid, code=code)


@router.put(ROOT + "/{agent_id}")
async def assign(tenant_id: UUID, agent_id: UUID, body: Tasks, user=Depends(admin)):
    async with AdminAsyncSessionLocal.begin() as db:
        uid = await db.scalar(
            text("""UPDATE remote_agents SET checks=CAST(:checks AS jsonb),targets=CAST(:targets AS jsonb),
         inventory_site_id=CASE WHEN :keep THEN inventory_site_id ELSE :site END
         WHERE tenant_id=:t AND id=:id AND revoked_at IS NULL RETURNING id"""),
            dict(
                t=tenant_id,
                id=agent_id,
                keep="site" not in body.model_fields_set,
                site=await inventory_site(db, tenant_id, body.site),
                checks=json.dumps(body.checks),
                targets=await targets(db, tenant_id, body),
            ),
        )
        if not uid:
            raise HTTPException(404, "Remote poller not found")
        await log_action(
            db, tenant_id, user.user_id, "agent_assigned", resource_id=str(uid), transactional=True
        )
        active = await db.execute(text("SELECT * FROM remote_agents WHERE id=:id"), dict(id=uid))
        a = active.one()
        valid = await approved(db, a)
        keep = [f"agent:{uid}:snmp:{d}" for d in valid]
        if valid:
            keep += [f"agent:{uid}:check:{n}" for n in a.checks] + [f"agent:{uid}:offline"]
        await clear_alerts(tenant_id, uid, keep=keep, devices=list(valid))
    return {"id": uid}


@router.delete(ROOT + "/{agent_id}")
async def revoke(tenant_id: UUID, agent_id: UUID, user=Depends(admin)):
    async with AdminAsyncSessionLocal.begin() as db:
        uid = await db.scalar(
            text("""UPDATE remote_agents SET pairing_digest=NULL,digest=NULL,revoked_at=now()
        WHERE tenant_id=:t AND id=:id AND revoked_at IS NULL RETURNING id"""),
            dict(t=tenant_id, id=agent_id),
        )
        if not uid:
            raise HTTPException(404, "Remote poller not found")
        await log_action(
            db, tenant_id, user.user_id, "agent_revoked", resource_id=str(uid), transactional=True
        )
    await clear_alerts(tenant_id, uid)
    return {"revoked": True}


@router.post("/agents/{agent_id}/pair")
@limiter.limit("10/minute")
async def pair(request: Request, agent_id: UUID, body: Pair):
    key = auth(request)
    if secrets.compare_digest(key, body.digest):
        raise HTTPException(422, "Use a separate device token")
    async with AdminAsyncSessionLocal.begin() as db:
        uid = await db.scalar(
            text("""UPDATE remote_agents SET pairing_digest=NULL,digest=:digest,last_seen=now()
        WHERE id=:id AND pairing_digest=:key AND expires_at>now() AND revoked_at IS NULL RETURNING id"""),
            dict(id=agent_id, digest=body.digest, key=key),
        )
        if not uid:
            raise HTTPException(401, "Invalid or expired pairing code")
    return {"paired": True}


async def authenticated(db, request, uid):
    a = (
        await db.execute(
            text(
                """SELECT * FROM remote_agents WHERE id=:id AND digest=:digest AND revoked_at IS NULL FOR UPDATE"""
            ),
            dict(id=uid, digest=auth(request)),
        )
    ).first()
    if not a:
        raise HTTPException(401, "Invalid or revoked agent")
    return a


async def approved(db, a):
    rows = await db.execute(
        text(
            "SELECT id,ip_address FROM devices WHERE tenant_id=:t AND id=ANY(CAST(:ids AS uuid[]))"
        ),
        dict(t=a.tenant_id, ids=list(a.targets)),
    )
    return dict(
        sorted((str(r.id), r.ip_address) for r in rows if a.targets[str(r.id)] == r.ip_address)
    )


async def assigned(db, a):
    """Enabled service checks of the agent's own organization that name it."""
    rows = await db.execute(
        text("""SELECT id,kind,target,port,options,interval_s,timeout_s FROM checks
            WHERE tenant_id=:t AND enabled AND agents @> ARRAY[CAST(:id AS uuid)]
            ORDER BY id LIMIT :most"""),
        dict(t=a.tenant_id, id=a.id, most=PER_AGENT),
    )
    return [dict(r._mapping) for r in rows]


@router.post("/agents/{agent_id}/heartbeat")
@limiter.limit("60/minute")
async def heartbeat(request: Request, agent_id: UUID, body: Heartbeat):
    async with AdminAsyncSessionLocal.begin() as db:
        a = await authenticated(db, request, agent_id)
        allowed = await approved(db, a)
        # A heartbeat without capabilities says nothing new about them.
        known = body.capabilities
        await db.execute(
            text("""UPDATE remote_agents SET last_seen=now(),queued=:queued,dropped=:dropped,
         agent_version=:version,outage=false,
         capabilities=COALESCE(CAST(:capabilities AS jsonb),capabilities) WHERE id=:id"""),
            dict(
                body.model_dump(),
                id=a.id,
                capabilities=None if known is None else json.dumps(known),
            ),
        )
        probes = await assigned(db, a)
    if a.outage:
        await clear_alerts(a.tenant_id, a.id, True)
    # `probes` is always present, so an agent can tell this server accepts capabilities.
    return dict(targets=allowed, checks=a.checks, interval=a.interval_seconds, probes=probes)


@router.get(ROOT)
async def agents(tenant_id: UUID, user=Depends(admin)):
    async with AdminAsyncSessionLocal.begin() as db:
        rows = (
            await db.execute(
                text("""SELECT id,label,site_id,inventory_site_id,event_unknown,event_rejected,tenant_id,checks,targets,interval_seconds,last_seen,queued,dropped,agent_version,capabilities,
        CASE WHEN revoked_at IS NOT NULL THEN 'Revoked' WHEN digest IS NULL THEN CASE WHEN expires_at<now() THEN 'Expired' ELSE 'Pending' END
        WHEN last_seen<now()-interval '3 seconds'*interval_seconds THEN 'Offline' ELSE 'Connected' END AS state
        FROM remote_agents WHERE tenant_id=:t ORDER BY created_at DESC"""),
                dict(t=tenant_id),
            )
        ).all()
        result = []
        async with AsyncSessionLocal.begin() as app:
            for a in rows:
                valid = await approved(db, a)
                recent = await read(app, scope(a))
                subjects = {f"check:{name}" for name in a.checks} | {f"snmp:{uid}" for uid in valid}
                result.append(
                    dict(
                        **a._mapping,
                        invalid=len(a.targets) - len(valid),
                        results=[r for r in recent if r["subject"] in subjects],
                    )
                )
    return result


async def clear_alerts(t, uid, outage_only=False, keep=(), devices=()):
    async with AsyncSessionLocal.begin() as db:
        await set_tenant_context(db, str(t))
        await db.execute(
            text("""UPDATE alert_events SET status='resolved',resolved_at=now()
        WHERE tenant_id=:t AND metric LIKE :metric AND NOT (metric=ANY(CAST(:keep AS text[])) AND device_id=ANY(CAST(:devices AS uuid[]))) AND status='firing' AND resolved_at IS NULL"""),
            dict(
                t=t,
                keep=list(keep),
                devices=list(devices),
                metric=f"agent:{uid}:" + ("offline" if outage_only else "%"),
            ),
        )


async def transition(db, a, device, key, bad, message):
    params = dict(t=a.tenant_id, d=device, m=f"agent:{a.id}:{key}", msg=message)
    if bad:
        await db.execute(
            text("""INSERT INTO alert_events(device_id,tenant_id,metric,status,severity,message)
          SELECT :d,:t,CAST(:m AS text),'firing','critical',:msg WHERE NOT EXISTS
          (SELECT 1 FROM alert_events WHERE tenant_id=:t AND device_id=:d AND metric=CAST(:m AS text) AND status='firing' AND resolved_at IS NULL)"""),
            params,
        )
    else:
        await db.execute(
            text("""UPDATE alert_events SET status='resolved',resolved_at=now()
          WHERE tenant_id=:t AND device_id=:d AND metric=CAST(:m AS text) AND status='firing' AND resolved_at IS NULL"""),
            params,
        )


async def check_outages():
    async with AdminAsyncSessionLocal.begin() as db:
        agents = (
            await db.execute(
                text("""UPDATE remote_agents SET outage=true WHERE digest IS NOT NULL AND NOT outage
           AND last_seen<now()-interval '3 seconds'*interval_seconds RETURNING *""")
            )
        ).all()
        for a in agents:
            pinned = await approved(db, a)
            if pinned:
                async with AsyncSessionLocal.begin() as app:
                    await set_tenant_context(app, str(a.tenant_id))
                    await transition(
                        app,
                        a,
                        UUID(next(iter(pinned))),
                        "offline",
                        True,
                        f"Remote poller {a.label} missed three heartbeats. {len(pinned)} device checks affected.",
                    )


async def watch():
    import logging

    while True:
        try:
            await check_outages()
        except Exception:
            logging.getLogger(__name__).error("Unable to check remote agent health")
        await asyncio.sleep(30)


@router.post("/agents/{agent_id}/results")
@limiter.limit("300/minute")
async def deliver(request: Request, agent_id: UUID, body: Delivery):
    now = datetime.now(UTC)
    count = 0
    async with AdminAsyncSessionLocal.begin() as db:
        a = await authenticated(db, request, agent_id)
        pinned = await approved(db, a)
        async with AsyncSessionLocal.begin() as app:
            await set_tenant_context(app, str(a.tenant_id))
            for r in [*body.checks, *body.readings]:
                if not now - timedelta(days=7) <= r.at <= now + timedelta(seconds=30):
                    continue
                if isinstance(r, Result):
                    if r.name not in a.checks or "\x00" in r.output + r.perfdata:
                        continue
                    subject = "check:" + r.name
                    payload = r.model_dump(exclude={"name", "at"})
                else:
                    if pinned.get(str(r.device)) != r.address or len(
                        set(c.name for c in r.interfaces)
                    ) != len(r.interfaces):
                        continue
                    subject = "snmp:" + str(r.device)
                    payload = {
                        "state": "OK" if r.uptime_ticks is not None else "UNKNOWN",
                        "ticks": r.uptime_ticks,
                        "linked_device": str(r.device),
                    }
                if not await save(app, scope(a), r.at, {subject: payload}):
                    continue
                count += 1
                if isinstance(r, Reading) and r.uptime_ticks is not None:
                    args = dict(t=a.tenant_id, d=r.device, at=r.at, up=r.uptime_ticks / 100)
                    await app.execute(
                        text("""INSERT INTO snmp_metrics(time,tenant_id,device_id,metric_name,metric_group,value_numeric,oid,index_value)
                    VALUES(:at,:t,:d,'uptime_seconds','remote',:up,'1.3.6.1.2.1.1.3.0','0')"""),
                        args,
                    )
                    for c in r.interfaces:
                        await app.execute(
                            text("""INSERT INTO interface_metrics(time,device_id,tenant_id,interface,rx_bytes,tx_bytes)
                          VALUES(:at,:d,:t,:iface,:rx,:tx)"""),
                            dict(
                                **args, iface=f"Remote {a.id.hex[:8]} · {c.name}", rx=c.rx, tx=c.tx
                            ),
                        )
                if not pinned or r.at < now - timedelta(seconds=3 * a.interval_seconds):
                    continue
                latest = await read(app, scope(a), subject)
                if latest[0]["observed_at"] != r.at:
                    continue
                if isinstance(r, Reading):
                    await app.execute(
                        text("""UPDATE devices SET status=:state,uptime_seconds=:up,last_seen=CASE WHEN :online THEN :at ELSE last_seen END
                      WHERE tenant_id=:t AND id=:d AND device_type='snmp' AND unifi_site_id IS NULL AND
                      snmp_profile_id IS NULL AND credential_profile_id IS NULL AND encrypted_credentials IS NULL AND encrypted_credentials_transit IS NULL
                      AND (last_seen IS NULL OR last_seen<=:at)"""),
                        dict(
                            t=a.tenant_id,
                            d=r.device,
                            at=r.at,
                            state="online" if r.uptime_ticks is not None else "offline",
                            online=r.uptime_ticks is not None,
                            up=r.uptime_ticks // 100 if r.uptime_ticks is not None else None,
                        ),
                    )
                    await transition(
                        app,
                        a,
                        r.device,
                        subject,
                        r.uptime_ticks is None,
                        f"Remote SNMP unavailable via {a.label}",
                    )
                else:
                    await transition(
                        app,
                        a,
                        UUID(next(iter(pinned))),
                        subject,
                        r.state != "OK",
                        f"Remote check {r.name} via {a.label} is not OK",
                    )
        if body.probes:
            # Stored only for checks that name this agent in its own organization.
            stored = await check_results.store(
                db, a.tenant_id, a.id, [p.model_dump() for p in body.probes]
            )
            count += stored
            if stored < len(body.probes):
                # Repeats, and results for checks that no longer name this agent.
                logger.info(
                    "Agent %s: %d of %d check results not stored",
                    a.id,
                    len(body.probes) - stored,
                    len(body.probes),
                )
    received = len(body.readings) + len(body.checks) + len(body.probes)
    return dict(received=received, inserted=count)


@router.post("/agents/{agent_id}/events")
@limiter.limit("120/minute")
async def events(request: Request, agent_id: UUID):
    """Received datagrams. Reply only after every accepted record is queued."""
    auth(request)
    body = await agent_events.read(request)
    now = datetime.now(UTC)
    async with AdminAsyncSessionLocal.begin() as db:
        a = await authenticated(db, request, agent_id)
        if not settings.TOD_COLLECTOR:
            raise HTTPException(503, "Collector is not enabled")
        messages, rejected = agent_events.attribute(
            a, await agent_events.bindings(db, a), body.events, now
        )
        if body.report:
            await agent_events.record(db, a, body.report, now)
    try:
        await agent_events.publish(messages)
    except Exception:
        # The agent keeps its rows and repeats the request.
        raise HTTPException(503, "Event queue unavailable") from None
    if rejected:
        async with AdminAsyncSessionLocal.begin() as db:
            await db.execute(
                text(
                    "UPDATE remote_agents SET event_rejected=event_rejected+:n WHERE id=:id AND revoked_at IS NULL"
                ),
                dict(id=a.id, n=rejected),
            )
    return dict(received=len(body.events), rejected=rejected)


class RemoteDevice(Strict):
    hostname: Label
    address: str = Field(max_length=64)


@router.post(ROOT + "/{agent_id}/devices")
async def add_device(tenant_id: UUID, agent_id: UUID, body: RemoteDevice, user=Depends(admin)):
    from ipaddress import ip_address
    from app.services.device import require_allowed_address

    try:
        ip = ip_address(body.address)
    except ValueError:
        raise HTTPException(422, "Enter a device IP address.") from None
    if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local:
        raise HTTPException(422, "Choose a unicast device address.")
    async with AdminAsyncSessionLocal.begin() as db:
        a = (
            await db.execute(
                text(
                    """SELECT targets FROM remote_agents WHERE tenant_id=:t AND id=:id AND digest IS NOT NULL FOR UPDATE"""
                ),
                dict(t=tenant_id, id=agent_id),
            )
        ).first()
        if not a or len(a.targets) >= 100:
            raise HTTPException(409, "Choose an enrolled remote poller below capacity.")
        async with AsyncSessionLocal.begin() as app:
            await set_tenant_context(app, str(tenant_id))
            await require_allowed_address(app, tenant_id, str(ip))
            uid = await app.scalar(
                text("""INSERT INTO devices(tenant_id,hostname,ip_address,device_type,snmp_port)
            SELECT :t,:name,CAST(:ip AS varchar),'snmp',161 WHERE NOT EXISTS (SELECT 1 FROM devices WHERE tenant_id=:t AND ip_address=CAST(:ip AS varchar))
            ON CONFLICT DO NOTHING RETURNING id"""),
                dict(t=tenant_id, name=body.hostname, ip=str(ip)),
            )
            if not uid:
                raise HTTPException(
                    409, "Address already in inventory. Assign the existing device."
                )
        await db.execute(
            text("UPDATE remote_agents SET targets=targets||CAST(:mapping AS jsonb) WHERE id=:id"),
            dict(id=agent_id, mapping=json.dumps({str(uid): str(ip)})),
        )
        await log_action(
            db, tenant_id, user.user_id, "agent_device_added", device_id=uid, transactional=True
        )
    return {"id": uid}
