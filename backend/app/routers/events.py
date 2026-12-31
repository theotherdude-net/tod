"""Unified events timeline API endpoint.

Provides a single GET endpoint that unions alert events
and config backup runs into a unified timeline for the dashboard.

RLS enforced via get_db() (app_user engine with tenant context).
"""

import logging
import re
from pydantic import BaseModel, ConfigDict, Field, field_validator
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from app.services.maintenance import ALERT_STATUS
from sqlalchemy.ext.asyncio import AsyncSession

from app.middleware.rbac import require_scope, require_human, require_operator_or_above
from app.services.audit_service import log_action
from app.services.evidence import history
from app.services.redaction import contains_secret
from app.database import get_db
from app.middleware.tenant_context import CurrentUser, _check_tenant_access, get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(tags=["events"])


# ---------------------------------------------------------------------------
# Unified events endpoint
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/events",
    summary="List unified events (alerts and config backups)",
    dependencies=[require_scope("devices:read")],
)
async def list_events(
    tenant_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200, description="Max events to return"),
    event_type: Optional[str] = Query(
        None,
        description="Filter by event type: alert or config_backup (legacy status_change returns no rows)",
    ),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return a unified list of recent events across alerts and config backups.

    Events are ordered by timestamp descending, limited to `limit` (default 50).
    RLS automatically filters to the tenant's data via the app_user session.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    if event_type and event_type not in ("alert", "status_change", "config_backup"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="event_type must be one of: alert or config_backup (legacy status_change returns no rows)",
        )

    events: list[dict[str, Any]] = []

    # 1. Alert events
    if not event_type or event_type == "alert":
        alert_result = await db.execute(
            text(f"""
                SELECT ae.id, {ALERT_STATUS}, ae.severity, ae.metric, ae.message,
                       ae.fired_at, ae.device_id, d.hostname, ae.resolved_at
                FROM alert_events ae
                LEFT JOIN devices d ON d.id = ae.device_id
                WHERE ae.resolved_at IS DISTINCT FROM ae.fired_at
                ORDER BY COALESCE(ae.resolved_at, ae.fired_at) DESC
                LIMIT :limit
            """),
            {"limit": limit},
        )
        for row in alert_result.fetchall():
            alert_status = row[1] or "firing"
            metric = row[3] or "alert"
            label = "Remote check" if metric.startswith("agent:") else metric.replace("_", " ")
            name = row[7] or "Device"
            title = f"{name} · {label} · {alert_status}"
            if row[8] and metric == "offline":
                seconds = int((row[8] - row[5]).total_seconds())
                elapsed = f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"
                title = f"{name} recovered after {elapsed}"
            events.append(
                {
                    "id": str(row[0]),
                    "event_type": "alert",
                    "severity": "info" if row[8] else row[2],
                    "title": title,
                    "description": re.sub(r"agent:[^ ]+", "Remote check", row[4] or label),
                    "device_hostname": row[7],
                    "device_id": str(row[6]) if row[6] else None,
                    "timestamp": (row[8] or row[5]).isoformat(),
                }
            )

    # Keep the legacy status_change filter valid but empty. A poll is not a transition.
    if not event_type or event_type == "config_backup":
        backup_result = await db.execute(
            text("""
                SELECT cbr.id, cbr.trigger_type, cbr.created_at,
                       cbr.device_id, d.hostname
                FROM config_backup_runs cbr
                LEFT JOIN devices d ON d.id = cbr.device_id
                ORDER BY cbr.created_at DESC
                LIMIT :limit
            """),
            {"limit": limit},
        )
        for row in backup_result.fetchall():
            trigger_type = row[1] or "manual"
            hostname = row[4] or "Unknown device"
            events.append(
                {
                    "id": str(row[0]),
                    "event_type": "config_backup",
                    "severity": "info",
                    "title": "Config backup",
                    "description": f"{trigger_type} backup completed for {hostname}",
                    "device_hostname": hostname,
                    "device_id": str(row[3]) if row[3] else None,
                    "timestamp": row[2].isoformat() if row[2] else None,
                }
            )

    # Sort all events by timestamp descending, then apply final limit
    events.sort(
        key=lambda e: e["timestamp"] or "",
        reverse=True,
    )

    return events[:limit]


@router.get(
    "/tenants/{tenant_id}/evidence",
    dependencies=[require_scope("devices:read"), require_scope("alerts:read")],
    summary="Read recent operational evidence without raw configuration or alert text",
)
async def evidence(
    tenant_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100000),
    device_id: uuid.UUID | None = None,
    record_id: uuid.UUID | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    return await _history(tenant_id, limit, offset, device_id, record_id, current_user, db)


async def _history(tenant_id, limit, offset, device_id, record_id, current_user, db, site=None):
    await _check_tenant_access(current_user, tenant_id, db)
    if site is not None:
        if not current_user.is_api_key or current_user.scopes != ["msp:evidence", f"site:{site}"]:
            raise HTTPException(403, "Site grant required")
        if not await db.scalar(
            text("SELECT id FROM sites WHERE tenant_id=:t AND id=:s"), dict(t=tenant_id, s=site)
        ):
            raise HTTPException(404, "Site unavailable")
    items = await history(
        db,
        tenant_id,
        limit=limit + 1,
        offset=offset,
        device_id=device_id,
        record_id=record_id,
        site=site,
    )
    await log_action(
        db,
        tenant_id,
        current_user.user_id,
        "evidence_read",
        device_id=device_id if items else None,
        resource_type="api_key" if site else None,
        resource_id=str(current_user.api_key_id) if site else None,
        details={
            "limit": limit,
            "offset": offset,
            "count": min(limit, len(items)),
            **({"msp_site": str(site)} if site else {}),
        },
        transactional=True,
    )
    return {"tenant_id": tenant_id, "items": items[:limit], "more": len(items) > limit}


class IncidentNote(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    body: str = Field(min_length=1, max_length=500)
    resolution: bool = False
    share_evidence: bool = False

    @field_validator("body")
    @classmethod
    def sanitized(cls, value):
        if not value.isprintable() or contains_secret(value):
            raise ValueError("Use one line without secrets")
        return value


NOTES = "/tenants/{tenant_id}/alerts/{alert_id}/notes"


@router.get(NOTES)
async def notes(
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    rows = await db.execute(
        text("""SELECT id,created_at,body,resolution,share_evidence,
         (author_id=:u OR :admin) AS removable FROM incident_notes
         WHERE tenant_id=:t AND alert_id=:a ORDER BY created_at DESC,id LIMIT 51"""),
        dict(
            t=tenant_id,
            a=alert_id,
            u=user.user_id,
            admin=user.role in ("super_admin", "tenant_admin"),
        ),
    )
    items = rows.mappings().all()
    return {"items": [dict(r) for r in items[:50]], "more": len(items) > 50}


@router.post(NOTES, status_code=201, dependencies=[Depends(require_operator_or_above)])
async def add_note(
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    data: IncidentNote,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    uid = await db.scalar(
        text("""INSERT INTO incident_notes(tenant_id,alert_id,author_id,body,resolution,share_evidence)
        SELECT tenant_id,id,:u,:body,:resolution,:share_evidence FROM alert_events
        WHERE tenant_id=:t AND id=:a AND device_id IS NOT NULL
        AND (NOT :resolution OR resolved_at IS NOT NULL) RETURNING id"""),
        dict(t=tenant_id, a=alert_id, u=user.user_id, **data.model_dump()),
    )
    if not uid:
        raise HTTPException(
            409,
            "Choose an available device alert. Only recovered alerts can have a verified resolution.",
        )
    await log_action(
        db,
        tenant_id,
        user.user_id,
        "incident_note.add",
        resource_type="incident_note",
        resource_id=str(uid),
        details={
            "alert_id": str(alert_id),
            "resolution": data.resolution,
            "shared": data.share_evidence,
        },
        transactional=True,
    )
    return {"id": uid}


@router.delete(
    NOTES + "/{note_id}", status_code=204, dependencies=[Depends(require_operator_or_above)]
)
async def delete_note(
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    note_id: uuid.UUID,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    uid = await db.scalar(
        text("""DELETE FROM incident_notes WHERE id=:id AND tenant_id=:t AND alert_id=:a
            AND (author_id=:u OR :admin) RETURNING id"""),
        dict(
            id=note_id,
            t=tenant_id,
            a=alert_id,
            u=user.user_id,
            admin=user.role in ("super_admin", "tenant_admin"),
        ),
    )
    if not uid:
        raise HTTPException(404, "Note unavailable")
    await log_action(
        db,
        tenant_id,
        user.user_id,
        "incident_note.remove",
        resource_type="incident_note",
        resource_id=str(uid),
        transactional=True,
    )


class EvidenceSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    term: str = Field(min_length=1, max_length=80, pattern=r"^[^%\r\n]+$")
    device_id: uuid.UUID | None = None

    @field_validator("term")
    @classmethod
    def printable(cls, term: str) -> str:
        if not term.isprintable():
            raise ValueError("Use a printable search term")
        return term


@router.post(
    "/tenants/{tenant_id}/evidence/search",
    dependencies=[require_scope("devices:read"), require_scope("alerts:read")],
)
async def search_evidence(
    tenant_id: uuid.UUID,
    query: EvidenceSearch,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return indexes into the same authorized window so related events stay available."""
    result = await evidence(tenant_id, 200, 0, query.device_id, None, current_user, db)
    return await _search(query, result)


MSP = "/tenants/{tenant_id}/sites/{site_id}/msp/evidence"


@router.get(MSP, dependencies=[require_scope("msp:evidence")])
async def site_record(
    tenant_id: uuid.UUID,
    site_id: uuid.UUID,
    record_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await _history(tenant_id, 2, 0, None, record_id, current_user, db, site_id)


@router.post(MSP + "/search", dependencies=[require_scope("msp:evidence")])
async def site_search(
    tenant_id: uuid.UUID,
    site_id: uuid.UUID,
    query: EvidenceSearch,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await _history(tenant_id, 200, 0, query.device_id, None, current_user, db, site_id)
    await _search(query, result)
    hits = result["matches"]
    return dict(
        tenant_id=tenant_id,
        site_id=site_id,
        items=[result["items"][i] for i in hits[:20]],
        more=result["more"] or len(hits) > 20,
    )


async def _search(query, result):
    import subprocess
    from starlette.concurrency import run_in_threadpool
    from app.services.rks_evidence import matches

    try:
        result["matches"] = await run_in_threadpool(matches, result["items"], query.term)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(503, "RKS search unavailable") from None
    return result


@router.post(
    "/tenants/{tenant_id}/evidence/resolutions/search",
    dependencies=[require_scope("devices:read"), require_scope("alerts:read")],
)
async def search_resolutions(
    tenant_id: uuid.UUID,
    query: EvidenceSearch,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.services.incident_context import library

    await _check_tenant_access(current_user, tenant_id, db)
    result = await library(db, tenant_id, query.device_id)
    await log_action(
        db,
        tenant_id,
        current_user.user_id,
        "resolution_search",
        details={"count": len(result["items"])},
        transactional=True,
    )
    await _search(query, result)
    hits = set(result.pop("matches"))
    result["items"] = [item for i, item in enumerate(result["items"]) if i in hits]
    return result


@router.get(
    "/tenants/{tenant_id}/evidence/incidents/{alert_id}",
    dependencies=[require_scope("devices:read"), require_scope("alerts:read")],
)
async def incident_context(
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.services.incident_context import CONTEXT, library

    await _check_tenant_access(current_user, tenant_id, db)
    row = (await db.execute(CONTEXT, dict(tenant=tenant_id, alert=alert_id))).mappings().first()
    if not row:
        raise HTTPException(404, "No recent offline or remote SNMP incident.")
    result = dict(row, tenant_id=tenant_id)
    await log_action(
        db,
        tenant_id,
        current_user.user_id,
        "incident_context",
        device_id=row["device_id"],
        details={"alert_id": str(alert_id)},
        transactional=True,
    )
    history = await library(db, tenant_id, before=row["fired_at"])
    try:
        await _search(EvidenceSearch(term=row["kind"]), history)
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        result["library_unavailable"] = True
        return result
    matches = [
        item
        for i, item in enumerate(history["items"])
        if i in history["matches"] and item["facts"]["metric"] == row["kind"]
    ]
    result["resolutions"] = matches[:5]
    result["more"] = history["more"] or len(matches) > 5
    return result
