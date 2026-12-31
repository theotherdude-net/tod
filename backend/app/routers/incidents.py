"""Incidents of one organization: the list, one page, its timeline and what a person may do.

For people signed in. No API key scope covers these routes.
"""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_admin_db, get_db
from app.middleware.rbac import require_human, require_operator_or_above
from app.middleware.tenant_context import CurrentUser, _check_tenant_access
from app.services import incident_page
from app.services.audit_service import log_action

router = APIRouter(tags=["incidents"])
ROOT = "/tenants/{tenant_id}/incidents"


@router.get(ROOT)
async def list_incidents(
    tenant_id: UUID,
    state: Literal["open", "past"] = "open",
    device_id: UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    return await incident_page.listing(
        db, tenant_id, current=state == "open", device=device_id, limit=limit
    )


@router.get(ROOT + "/{incident_id}")
async def incident(
    tenant_id: UUID,
    incident_id: UUID,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    found = await incident_page.page(db, tenant_id, incident_id)
    if found is None:
        raise HTTPException(404, "Incident not found")
    return found


@router.get(ROOT + "/{incident_id}/timeline")
async def incident_timeline(
    tenant_id: UUID,
    incident_id: UUID,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    found = await incident_page.timeline(db, tenant_id, incident_id)
    if found is None:
        raise HTTPException(404, "Incident not found")
    return found


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["acknowledge", "close"]


@router.post(ROOT + "/{incident_id}/actions", dependencies=[Depends(require_operator_or_above)])
async def act(
    tenant_id: UUID,
    incident_id: UUID,
    body: Action,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
    service: AsyncSession = Depends(get_admin_db),
):
    """Acknowledge every firing alert of an incident, or close it.

    A person may read an incident but not write one, so the service login does, after the
    person's own access is checked. Closing stops nothing: an alert that still fires goes on.
    """
    await _check_tenant_access(user, tenant_id, db)
    p = dict(t=tenant_id, id=incident_id, u=user.user_id)
    state = await db.scalar(text("SELECT state FROM incidents WHERE tenant_id=:t AND id=:id"), p)
    if state is None:
        raise HTTPException(404, "Incident not found")
    if body.action == "acknowledge":
        done = await service.execute(
            text("""UPDATE alert_events a SET acknowledged_at=now(),acknowledged_by=:u
                FROM incident_alerts l WHERE l.tenant_id=:t AND l.incident_id=:id
                  AND a.id=l.alert_id AND a.tenant_id=:t
                  AND a.resolved_at IS NULL AND a.acknowledged_at IS NULL"""),
            p,
        )
    else:
        done = await service.execute(
            text("""UPDATE incidents SET state='closed',closed_at=now(),touched_by_operator=true
                WHERE tenant_id=:t AND id=:id AND state<>'closed'"""),
            p,
        )
    if done.rowcount:
        await service.execute(
            text("""INSERT INTO incident_actions(tenant_id,incident_id,actor_id,action)
                VALUES(:t,:id,:u,:action)"""),
            dict(p, action=body.action),
        )
        await log_action(
            service, tenant_id, user.user_id, "incident_" + body.action,
            resource_type="incident", resource_id=str(incident_id), transactional=True,
        )  # fmt: skip
    return dict(action=body.action, changed=bool(done.rowcount), count=done.rowcount)
