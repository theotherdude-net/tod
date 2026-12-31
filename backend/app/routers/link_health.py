"""Link health of one device, as the device page shows it."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.middleware.rbac import require_scope
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.middleware.tenant_context import _check_device_tenant_access as _check_tenant_access
from app.services import link_health

router = APIRouter(tags=["link-health"])


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/link-health",
    summary="Errors, link-downs and speed of each interface over the last 15 minutes",
    dependencies=[require_scope("devices:read")],
)
async def device_link_health(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Growth is worked out here and is null when it cannot be known. Findings are decided here."""
    await _check_tenant_access(current_user, tenant_id, db)
    if not await db.scalar(
        text("SELECT 1 FROM devices WHERE tenant_id=:t AND id=:d"), dict(t=tenant_id, d=device_id)
    ):
        raise HTTPException(404, "Device not found")
    now = datetime.now(UTC)
    samples, events, medians, cut = await link_health.read(db, tenant_id, device_id, now)
    return link_health.report(samples, events, now, medians=medians, cut=cut)
