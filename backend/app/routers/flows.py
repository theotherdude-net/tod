"""Top talkers from stored flow minutes. Viewers and above, and API keys holding flows:read."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.middleware.rbac import require_scope
from app.middleware.tenant_context import CurrentUser, _check_tenant_access, get_current_user
from app.services.audit_service import log_action
from app.services.flows import top
from app.services.loss import gaps, within

router = APIRouter(tags=["flows"])
# A conversation list has many more groups per minute than the others.
WINDOW, TALKS = timedelta(days=7), timedelta(hours=24)
AUDIT_EVERY = timedelta(minutes=15)
# A client that asks for the longest range up to now subtracts it from its own clock,
# which the request then leaves behind. Under the minute that flows are stored by.
SLACK = timedelta(seconds=30)
By = Literal["source", "destination", "conversation", "application"]


def window(start, stop, now, longest):
    """The range to read, or None for one that is empty or longer than allowed."""
    if stop is None and start is not None and timedelta(0) < now - longest - start <= SLACK:
        # Open-ended and begun the longest time before the client asked: keep it to the limit.
        start = now - longest
    stop = stop or now
    start = start or stop - timedelta(hours=1)
    return (start, stop) if start < stop <= start + longest else None


@router.get("/tenants/{tenant_id}/flows/top", dependencies=[require_scope("flows:read")])
async def flows_top(
    tenant_id: UUID,
    start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    stop: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    device_id: UUID | None = None,
    interface: Annotated[int | None, Query(ge=0, lt=2**32)] = None,
    interface_name: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    by: By | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    now = datetime.now(UTC)
    if device_id is None and by:
        raise HTTPException(422, "Choose a device to group its flows.")
    if interface_name is not None and (device_id is None or interface is not None):
        raise HTTPException(422, "Give an interface name with a device and without a number.")
    by = by or "source"
    if not (span := window(start, stop, now, TALKS if by == "conversation" else WINDOW)):
        days = "24 hours" if by == "conversation" else "7 days"
        raise HTTPException(422, f"Choose a time range of up to {days}.")
    start, stop = span
    try:
        found = await top(
            db, tenant_id, start, stop, device_id, interface, by, limit, interface_name
        )
        # Flow loss in the same range: this exporter's and the organization's.
        found["gaps"] = await gaps(db, within(tenant_id, ["flow"], device_id, start, stop))
        recent = await db.scalar(
            text("""SELECT 1 FROM audit_logs WHERE tenant_id=:t AND user_id=:u
                AND action='flows_read' AND created_at>:since LIMIT 1"""),
            dict(t=tenant_id, u=user.user_id, since=now - AUDIT_EVERY),
        )
    except DBAPIError as e:
        if getattr(e.orig, "sqlstate", None) != "57014":
            raise
        raise HTTPException(
            503, "That took too long. Choose a shorter time range.", headers={"Retry-After": "30"}
        )
    if not recent:
        # Who read who talked to whom, and when. Never what they asked for.
        await log_action(
            db, tenant_id, user.user_id, "flows_read", "flow_minutes", transactional=True
        )
    return found
