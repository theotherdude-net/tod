"""Service checks for one organization. Admins define them in person. Members read them."""

import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_admin_db, get_db
from app.middleware.rbac import require_human, require_scope, require_tenant_admin_or_above
from app.middleware.tenant_context import CurrentUser, _check_tenant_access, get_current_user
from app.services.audit_service import log_action
from app.services.checks import (
    COLUMNS,
    SERVER_KINDS,
    Check,
    normalize,
    verdict,
    within_limits,
)

router = APIRouter(tags=["checks"])
ROOT = "/tenants/{tenant_id}/checks"
# A check names a target and often a device, and its state reads like an alert.
READ = [require_scope("alerts:read"), require_scope("devices:read")]
WRITE = [Depends(require_human)]
_SET = """name=:name,kind=:kind,target=:target,port=:port,options=CAST(:options AS jsonb),
    interval_s=:interval_s,timeout_s=:timeout_s,from_server=:from_server,
    agents=CAST(:agents AS uuid[]),failing_after=:failing_after,min_vantages=:min_vantages,
    device_id=:device_id,enabled=:enabled"""


async def _prepare(db, service, tenant_id, body, existing=None):
    row = await normalize(db, tenant_id, body)
    if body.device_id and not await db.scalar(
        text("SELECT 1 FROM devices WHERE tenant_id=:t AND id=:d"),
        dict(t=tenant_id, d=body.device_id),
    ):
        raise HTTPException(404, "Device not found")
    if body.agents:
        # Agents are not readable by the app role. Only this organization's live ones count.
        known = await service.scalar(
            text("""SELECT count(*) FROM remote_agents WHERE tenant_id=:t AND revoked_at IS NULL
                AND id=ANY(CAST(:agents AS uuid[]))"""),
            dict(t=tenant_id, agents=body.agents),
        )
        if known != len(body.agents):
            raise HTTPException(404, "Remote poller not found")
    await within_limits(db, tenant_id, row, existing)
    return dict(row, t=tenant_id, options=json.dumps(row["options"]))


def _shown(row):
    return dict(row._mapping)


SERVER = "TOD server"
# What the server's runner can do. Traceroute needs a raw socket, which TOD does not take.
# Enough of each place's newest results to count a run of failures.
_RECENT = text("""
    SELECT r.check_id,r.vantage_id,r.at,r.state,r.latency_ms
    FROM checks c CROSS JOIN LATERAL (
        SELECT check_id,vantage_id,at,state,latency_ms FROM check_results
        WHERE tenant_id=c.tenant_id AND check_id=c.id
          AND at > now() - make_interval(secs => c.interval_s * (c.failing_after + 3))
    ) r
    WHERE c.tenant_id=:t AND c.enabled
""")


async def _agents(db):
    """Names and abilities of this organization's agents. The app role cannot read the table."""
    found = await db.execute(text("SELECT id,label,capabilities FROM check_places() ORDER BY 2,1"))
    return found.all()


@router.get(ROOT, dependencies=READ)
async def list_checks(
    tenant_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    p = dict(t=tenant_id)
    found = await db.execute(
        text(f"SELECT {COLUMNS} FROM checks WHERE tenant_id=:t ORDER BY name,id"), p
    )
    results = {}
    for r in (await db.execute(_RECENT, p)).mappings():
        results.setdefault(r["check_id"], []).append(r)
    names = {a.id: a.label for a in await _agents(db)}
    now, items = datetime.now(UTC), []
    for row in found.mappings():
        item = dict(row, verdict=None)
        if row["enabled"]:
            v = verdict(row, results.get(row["id"], []), now)
            item["verdict"] = dict(
                state=v["state"],
                since=v["since"],
                places=[
                    dict(
                        id=None if place == "server" else place,
                        name=SERVER
                        if place == "server"
                        else names.get(place, "A removed remote poller"),
                        state=next(s for s in ("failing", "passing", "silent") if place in v[s]),
                        latest=seen["state"],
                        at=seen["at"],
                        latency_ms=seen["latency_ms"],
                        failures=seen["failures"],
                    )
                    for place, seen in v["by_vantage"].items()
                ],
            )
        items.append(item)
    return dict(items=items)


@router.get(ROOT + "/places", dependencies=READ)
async def places(
    tenant_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Where a check can run from, and which kinds each place can run."""
    await _check_tenant_access(user, tenant_id, db)
    return dict(
        items=[dict(id=None, name=SERVER, kinds=SERVER_KINDS)]
        + [dict(id=a.id, name=a.label, kinds=a.capabilities) for a in await _agents(db)]
    )


@router.post(ROOT, status_code=201, dependencies=WRITE)
async def create_check(
    tenant_id: UUID,
    body: Check,
    user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_db),
    service: AsyncSession = Depends(get_admin_db),
):
    await _check_tenant_access(user, tenant_id, db)
    p = await _prepare(db, service, tenant_id, body)
    try:
        async with db.begin_nested():
            made = (
                await db.execute(
                    text(f"""INSERT INTO checks(tenant_id,name,kind,target,port,options,interval_s,
                        timeout_s,from_server,agents,failing_after,min_vantages,device_id,enabled)
                    VALUES(:t,:name,:kind,:target,:port,CAST(:options AS jsonb),:interval_s,
                        :timeout_s,:from_server,CAST(:agents AS uuid[]),:failing_after,
                        :min_vantages,:device_id,:enabled) RETURNING {COLUMNS}"""),
                    p,
                )
            ).one()
    except IntegrityError:
        raise HTTPException(409, "A check with this name already exists.")
    await log_action(
        db, tenant_id, user.user_id, "check_created", "check", str(made.id),
        device_id=body.device_id, details=dict(name=body.name, kind=body.kind), transactional=True,
    )  # fmt: skip
    return _shown(made)


# The lock results are judged under, so a result in flight cannot reopen what is closed here.
_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('check:' || :id, 0))"


async def _close_alert(db, tenant_id, check_id, keep=None):
    """Close the check's open alert, except one on the device it still names.

    Results judge a check. One that is deleted, turned off or moved gets no more of them.
    """
    await db.execute(text(_LOCK), dict(id=str(check_id)))
    await db.execute(
        text("""UPDATE alert_events SET status='resolved',resolved_at=now()
            WHERE tenant_id=:t AND metric=:m AND rule_id IS NULL AND status='firing'
              AND resolved_at IS NULL AND device_id IS DISTINCT FROM CAST(:keep AS uuid)"""),
        dict(t=tenant_id, m=f"check:{check_id}", keep=keep),
    )


@router.put(ROOT + "/{check_id}", dependencies=WRITE)
async def change_check(
    tenant_id: UUID,
    check_id: UUID,
    body: Check,
    user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_db),
    service: AsyncSession = Depends(get_admin_db),
):
    await _check_tenant_access(user, tenant_id, db)
    p = await _prepare(db, service, tenant_id, body, check_id)
    try:
        async with db.begin_nested():
            made = (
                await db.execute(
                    text(f"""UPDATE checks SET {_SET},updated_at=now()
                        WHERE tenant_id=:t AND id=:id RETURNING {COLUMNS}"""),
                    dict(p, id=check_id),
                )
            ).first()
    except IntegrityError:
        raise HTTPException(409, "A check with this name already exists.")
    if not made:
        raise HTTPException(404, "Check not found")
    if not made.enabled or made.device_id is None:
        await _close_alert(db, tenant_id, check_id)
    else:
        await _close_alert(db, tenant_id, check_id, made.device_id)
    await log_action(
        db, tenant_id, user.user_id, "check_changed", "check", str(check_id),
        device_id=body.device_id, details=dict(name=body.name, kind=body.kind), transactional=True,
    )  # fmt: skip
    return _shown(made)


@router.delete(ROOT + "/{check_id}", status_code=204, dependencies=WRITE)
async def delete_check(
    tenant_id: UUID,
    check_id: UUID,
    user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    gone = await db.scalar(
        text("DELETE FROM checks WHERE tenant_id=:t AND id=:id RETURNING name"),
        dict(t=tenant_id, id=check_id),
    )
    if gone is None:
        raise HTTPException(404, "Check not found")
    await _close_alert(db, tenant_id, check_id)
    await log_action(
        db, tenant_id, user.user_id, "check_deleted", "check", str(check_id),
        details=dict(name=gone), transactional=True,
    )  # fmt: skip
    return Response(status_code=204)


@router.get(ROOT + "/{check_id}/results", dependencies=READ)
async def check_results(
    tenant_id: UUID,
    check_id: UUID,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    p = dict(t=tenant_id, id=check_id, limit=limit)
    if not await db.scalar(text("SELECT 1 FROM checks WHERE tenant_id=:t AND id=:id"), p):
        raise HTTPException(404, "Check not found")
    found = await db.execute(
        text("""SELECT at,vantage_id,state,latency_ms,loss_pct,detail FROM check_results
            WHERE tenant_id=:t AND check_id=:id AND at>now()-interval '30 days'
            ORDER BY at DESC,id LIMIT :limit"""),
        p,
    )
    return dict(items=[_shown(r) for r in found.all()])
