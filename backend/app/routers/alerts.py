"""Alert management API endpoints.

Tenant-scoped routes under /api/tenants/{tenant_id}/ for:
- Alert rules CRUD (list, create, update, delete, toggle)
- Notification channels CRUD (list, create, update, delete, test)
- Alert events listing with pagination and filtering
- Active alert count for nav badge
- Acknowledge and silence actions
- Device-scoped alert listing

RLS enforced via get_db() (app_user engine with tenant context).
RBAC: viewer = read-only (GET); operator and above = write (POST/PUT/PATCH/DELETE).
"""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
import re
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from app.services.maintenance import ALERT_STATUS, held
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db, set_tenant_context
from app.middleware.rate_limit import limiter
from app.middleware.rbac import require_human, require_scope
from app.middleware.tenant_context import CurrentUser, _check_tenant_access, get_current_user
from app.services.audit_service import log_action

logger = logging.getLogger(__name__)

router = APIRouter(tags=["alerts"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _can_write(current_user: CurrentUser) -> bool:
    """Viewers are read-only; API keys need the alerts:write scope."""
    if current_user.role == "viewer":
        return False
    if current_user.role == "api_key":
        return "alerts:write" in (current_user.scopes or [])
    return True


def _require_write(current_user: CurrentUser) -> None:
    """Raise 403 for read-only callers (viewer role, API key without alerts:write)."""
    if not _can_write(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Read-only access: alert changes need an operator role or the alerts:write scope.",
        )


def _mask_url(url: Optional[str]) -> Optional[str]:
    """Keep scheme, host and port only: webhook URLs are secrets.

    Userinfo (user:secret@host) is dropped with the path, and a stored value
    that does not parse is shown as a constant placeholder rather than failing
    the whole list.
    """
    if not url:
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return "…"
    if not parts.scheme or not host:
        return "…"
    return f"{parts.scheme}://{host}{f':{port}' if port else ''}/…"


async def _require_tenant_targets(
    db: AsyncSession, tenant_id: uuid.UUID, body: "AlertRuleCreate"
) -> None:
    """Check the selected target explicitly even for cross-tenant administrators."""
    checks = (
        ("devices", "device_id", "Device", body.device_id),
        ("device_groups", "group_id", "Device group", body.group_id),
        ("sites", "site_id", "Site", body.site_id),
        ("device_tags", "tag_id", "Tag", body.tag_id),
    )
    if sum(value is not None for _, _, _, value in checks) > 1:
        raise HTTPException(422, "Select only one rule scope")
    for table, field, label, value in checks:
        if not value:
            continue
        try:
            wanted = uuid.UUID(value)
        except ValueError:
            raise HTTPException(422, f"{field} must be a UUID")
        result = await db.execute(
            text(f"SELECT 1 FROM {table} WHERE id = :id AND tenant_id = :tenant"),  # noqa: S608 - table from a fixed tuple
            {"id": wanted, "tenant": tenant_id},
        )
        if result.scalar_one_or_none() is None:
            raise HTTPException(404, f"{label} not found: {wanted}")


async def _require_tenant_channels(db: AsyncSession, channel_ids: list[str]) -> None:
    """404 unless every id is a notification channel visible in this tenant.

    ``db`` is the RLS-scoped session; the alert_rule_channels policy constrains
    the rule side, so the channel side is checked here.
    """
    if not channel_ids:
        return
    try:
        wanted = [uuid.UUID(c) for c in channel_ids]
    except ValueError:
        raise HTTPException(422, "channel_ids must be UUIDs")
    result = await db.execute(
        text("SELECT id FROM notification_channels WHERE id = ANY(:ids)"), {"ids": wanted}
    )
    found = {str(row[0]) for row in result.fetchall()}
    missing = [str(c) for c in wanted if str(c) not in found]
    if missing:
        raise HTTPException(404, f"Notification channel not found: {', '.join(missing)}")


EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")

ALLOWED_METRICS = {
    "cpu_load",
    "memory_used_pct",
    "disk_used_pct",
    "temperature",
    "signal_strength",
    "ccq",
    "client_count",
    "link_flapping",
    "link_errors_rising",
    "link_speed_drop",
}
ALLOWED_OPERATORS = {"gt", "lt", "gte", "lte"}
# A device with no link-downs, no rising errors and no speed drop measures zero, and a quiet
# device is not evaluated again. A link rule that is true at zero could never be seen to fire.
LINK_METRICS = {"link_flapping", "link_errors_rising", "link_speed_drop"}


async def _is_offline_rule(db: AsyncSession, rule_id: uuid.UUID, body: "AlertRuleCreate") -> bool:
    """The default offline rule watches for one thing. It can be renamed, silenced and routed."""
    metric = await db.scalar(
        text("SELECT metric FROM alert_rules WHERE id = CAST(:id AS uuid)"), {"id": str(rule_id)}
    )
    if metric != "device_offline":
        return False
    if (body.metric, body.operator, body.threshold) != ("device_offline", "eq", 1):
        raise HTTPException(422, "The offline rule cannot watch for anything else.")
    return True


async def _audit_channel(
    db: AsyncSession,
    user: CurrentUser,
    tenant_id: uuid.UUID,
    change: str,
    channel_id: Any,
    **details,
) -> None:
    """Where alerts are sent matters as much as the rules. Addresses that are secrets stay out."""
    await log_action(
        db,
        tenant_id,
        user.user_id,
        f"notification_channel_{change}",
        resource_type="notification_channel",
        resource_id=str(channel_id),
        details=details,
    )


def _require_link_rule_false_at_zero(metric: str, operator: str, threshold: float) -> None:
    from app.services.alert_evaluator import _check_threshold

    if metric in LINK_METRICS and _check_threshold(0, operator, threshold):
        raise HTTPException(
            422,
            "A link health rule must not be true at zero. Use gt (>) or gte (>=) with a threshold "
            "above zero, for example gte 3.",
        )


ALLOWED_SEVERITIES = {"critical", "warning", "info"}


# ---------------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------------


class AlertRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    metric: str
    operator: str
    threshold: float
    duration_polls: int = 1
    severity: str = "warning"
    device_id: Optional[str] = None
    group_id: Optional[str] = None
    site_id: Optional[str] = None
    tag_id: Optional[str] = None
    channel_ids: list[str] = []
    enabled: bool = True


class AlertRuleUpdate(AlertRuleCreate):
    pass


class ChannelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    channel_type: str  # "email", "webhook", or "slack"
    smtp_host: Optional[str] = None
    smtp_port: Optional[int] = None
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None  # plaintext — will be encrypted before storage
    smtp_use_tls: bool = False
    from_address: Optional[str] = None
    to_address: Optional[str] = None
    webhook_url: Optional[str] = None
    slack_webhook_url: Optional[str] = None

    @model_validator(mode="after")
    def validate_email_fields(self):
        if self.channel_type == "email":
            missing = []
            if not self.smtp_host:
                missing.append("smtp_host")
            if not self.smtp_port:
                missing.append("smtp_port")
            if not self.to_address:
                missing.append("to_address")
            if missing:
                raise ValueError(f"Email channels require: {', '.join(missing)}")
            if self.to_address and not EMAIL_REGEX.match(self.to_address):
                raise ValueError(f"Invalid email address: {self.to_address}")
            if self.from_address and not EMAIL_REGEX.match(self.from_address):
                raise ValueError(f"Invalid from address: {self.from_address}")
        return self


class ChannelUpdate(ChannelCreate):
    """The same fields. A password left out keeps the saved one."""


class SilenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duration_minutes: int


# =========================================================================
# ALERT RULES CRUD
# =========================================================================


@router.get(
    "/tenants/{tenant_id}/alert-rules/preview",
    dependencies=[require_scope("alerts:read")],
)
async def preview_rule(
    tenant_id: uuid.UUID,
    metric: str,
    operator: str,
    threshold: float,
    group_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
    tag_id: uuid.UUID | None = None,
    device_id: uuid.UUID | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Compare recent readings without modifying breach counters or sending notifications."""
    from app.services.alert_evaluator import _check_threshold, _extract_metrics

    await _check_tenant_access(current_user, tenant_id, db)
    if metric not in ALLOWED_METRICS or operator not in ALLOWED_OPERATORS:
        raise HTTPException(422, "Unsupported metric or comparison")
    if metric in LINK_METRICS:
        # These are worked out over 15 minutes of readings, not from the latest one.
        raise HTTPException(
            422, "There is no preview for link health rules. The device page shows the values."
        )
    wireless = metric in {"ccq", "signal_strength", "client_count"}
    if wireless:
        sample = """
            SELECT json_agg(json_build_object('avg_signal', avg_signal, 'ccq', ccq,
                'client_count', client_count)) AS radios
            FROM wireless_metrics w WHERE w.device_id=d.id AND w.time=(
                SELECT max(time) FROM wireless_metrics WHERE device_id=d.id
                AND time > now() - interval '10 minutes')
        """
    else:
        sample = """
            SELECT temperature, total_disk, free_disk
            FROM health_metrics WHERE device_id=d.id AND time > now() - interval '10 minutes'
            ORDER BY time DESC LIMIT 1
        """
    rows = await db.execute(
        text(f"""
            SELECT d.hostname, d.last_cpu_load, d.last_memory_used_pct,
                   d.last_seen > now() - interval '10 minutes' AS recent, m.*
            FROM devices d LEFT JOIN LATERAL ({sample}) m ON true
            WHERE d.tenant_id=:tenant AND (CAST(:device AS uuid) IS NULL OR d.id=:device)
              AND (CAST(:site_id AS uuid) IS NULL OR d.site_id=:site_id)
              AND (CAST(:tag_id AS uuid) IS NULL OR EXISTS (
                SELECT 1 FROM device_tag_assignments a
                WHERE a.device_id=d.id AND a.tag_id=:tag_id))
              AND (CAST(:group_id AS uuid) IS NULL OR EXISTS (
                SELECT 1 FROM device_group_memberships g
                WHERE g.device_id=d.id AND g.group_id=:group_id))
            ORDER BY d.hostname
        """),
        {
            "tenant": tenant_id,
            "device": device_id,
            "group_id": group_id,
            "site_id": site_id,
            "tag_id": tag_id,
        },
    )
    matches = []
    sampled = total = 0
    for row in rows.mappings():
        total += 1
        if wireless:
            values = _extract_metrics("wireless", {"wireless": row["radios"] or []})
        else:
            values = _extract_metrics("health", {"health": row})
            if row["recent"]:
                values.update(
                    cpu_load=row["last_cpu_load"], memory_used_pct=row["last_memory_used_pct"]
                )
        value = values.get(metric)
        if value is not None:
            sampled += 1
            if _check_threshold(value, operator, threshold):
                matches.append(row["hostname"])
    return {"matches": len(matches), "examples": matches[:5], "sampled": sampled, "total": total}


@router.get(
    "/tenants/{tenant_id}/alert-rules",
    summary="List all alert rules for tenant",
    dependencies=[require_scope("alerts:read")],
)
async def list_alert_rules(
    tenant_id: uuid.UUID,
    enabled: Optional[bool] = Query(None),
    metric: Optional[str] = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await _check_tenant_access(current_user, tenant_id, db)

    filters = ["1=1"]
    params: dict[str, Any] = {}

    if enabled is not None:
        filters.append("ar.enabled = :enabled")
        params["enabled"] = enabled
    if metric:
        filters.append("ar.metric = :metric")
        params["metric"] = metric

    where = " AND ".join(filters)

    result = await db.execute(
        text(f"""
            SELECT ar.id, ar.tenant_id, ar.device_id, ar.group_id,
                   ar.name, ar.metric, ar.operator, ar.threshold,
                   ar.duration_polls, ar.severity, ar.enabled, ar.is_default,
                   ar.created_at,
                   COALESCE(
                       (SELECT json_agg(arc.channel_id)
                        FROM alert_rule_channels arc
                        WHERE arc.rule_id = ar.id),
                       '[]'::json
                   ) AS channel_ids, ar.site_id, ar.tag_id
            FROM alert_rules ar
            WHERE {where}
            ORDER BY ar.created_at DESC
        """),
        params,
    )

    rows = result.fetchall()
    return [
        {
            "id": str(row[0]),
            "tenant_id": str(row[1]),
            "device_id": str(row[2]) if row[2] else None,
            "group_id": str(row[3]) if row[3] else None,
            "site_id": str(row[14]) if row[14] else None,
            "tag_id": str(row[15]) if row[15] else None,
            "name": row[4],
            "metric": row[5],
            "operator": row[6],
            "threshold": float(row[7]),
            "duration_polls": row[8],
            "severity": row[9],
            "enabled": row[10],
            "is_default": row[11],
            "created_at": row[12].isoformat() if row[12] else None,
            "channel_ids": [str(c) for c in (row[13] if isinstance(row[13], list) else [])],
        }
        for row in rows
    ]


@router.post(
    "/tenants/{tenant_id}/alert-rules",
    summary="Create alert rule",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def create_alert_rule(
    request: Request,
    tenant_id: uuid.UUID,
    body: AlertRuleCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    if body.metric not in ALLOWED_METRICS:
        raise HTTPException(422, f"metric must be one of: {', '.join(sorted(ALLOWED_METRICS))}")
    if body.operator not in ALLOWED_OPERATORS:
        raise HTTPException(422, f"operator must be one of: {', '.join(sorted(ALLOWED_OPERATORS))}")
    if body.severity not in ALLOWED_SEVERITIES:
        raise HTTPException(
            422, f"severity must be one of: {', '.join(sorted(ALLOWED_SEVERITIES))}"
        )
    _require_link_rule_false_at_zero(body.metric, body.operator, body.threshold)
    await _require_tenant_channels(db, body.channel_ids)
    await _require_tenant_targets(db, tenant_id, body)

    rule_id = str(uuid.uuid4())

    await db.execute(
        text("""
            INSERT INTO alert_rules
                (id, tenant_id, device_id, group_id, site_id, tag_id, name, metric, operator,
                 threshold, duration_polls, severity, enabled)
            VALUES
                (CAST(:id AS uuid), CAST(:tenant_id AS uuid),
                 CAST(:device_id AS uuid), CAST(:group_id AS uuid),
                 CAST(:site_id AS uuid), CAST(:tag_id AS uuid),
                 :name, :metric, :operator, :threshold, :duration_polls,
                 :severity, :enabled)
        """),
        {
            "id": rule_id,
            "tenant_id": str(tenant_id),
            "device_id": body.device_id,
            "group_id": body.group_id,
            "site_id": body.site_id,
            "tag_id": body.tag_id,
            "name": body.name,
            "metric": body.metric,
            "operator": body.operator,
            "threshold": body.threshold,
            "duration_polls": body.duration_polls,
            "severity": body.severity,
            "enabled": body.enabled,
        },
    )

    # Create channel associations
    for ch_id in body.channel_ids:
        await db.execute(
            text("""
                INSERT INTO alert_rule_channels (rule_id, channel_id)
                VALUES (CAST(:rule_id AS uuid), CAST(:channel_id AS uuid))
            """),
            {"rule_id": rule_id, "channel_id": ch_id},
        )

    await db.commit()

    try:
        await log_action(
            db,
            tenant_id,
            current_user.user_id,
            "alert_rule_create",
            resource_type="alert_rule",
            resource_id=rule_id,
            details={"name": body.name, "metric": body.metric, "severity": body.severity},
        )
    except Exception as exc:
        logger.warning("Audit operation failed (%s)", type(exc).__name__)

    return {
        "id": rule_id,
        "tenant_id": str(tenant_id),
        "name": body.name,
        "metric": body.metric,
        "operator": body.operator,
        "threshold": body.threshold,
        "duration_polls": body.duration_polls,
        "severity": body.severity,
        "enabled": body.enabled,
        "channel_ids": body.channel_ids,
        "site_id": body.site_id,
        "tag_id": body.tag_id,
        "device_id": body.device_id,
        "group_id": body.group_id,
    }


@router.put(
    "/tenants/{tenant_id}/alert-rules/{rule_id}",
    summary="Update alert rule",
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def update_alert_rule(
    request: Request,
    tenant_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: AlertRuleUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    offline = await _is_offline_rule(db, rule_id, body)
    if not offline and body.metric not in ALLOWED_METRICS:
        raise HTTPException(422, f"metric must be one of: {', '.join(sorted(ALLOWED_METRICS))}")
    if not offline and body.operator not in ALLOWED_OPERATORS:
        raise HTTPException(422, f"operator must be one of: {', '.join(sorted(ALLOWED_OPERATORS))}")
    if body.severity not in ALLOWED_SEVERITIES:
        raise HTTPException(
            422, f"severity must be one of: {', '.join(sorted(ALLOWED_SEVERITIES))}"
        )
    _require_link_rule_false_at_zero(body.metric, body.operator, body.threshold)
    await _require_tenant_channels(db, body.channel_ids)
    await _require_tenant_targets(db, tenant_id, body)

    result = await db.execute(
        text("""
            UPDATE alert_rules
            SET name = :name, metric = :metric, operator = :operator,
                threshold = :threshold, duration_polls = :duration_polls,
                severity = :severity, device_id = CAST(:device_id AS uuid),
                group_id = CAST(:group_id AS uuid), site_id = CAST(:site_id AS uuid),
                tag_id = CAST(:tag_id AS uuid), enabled = :enabled
            WHERE id = CAST(:rule_id AS uuid)
            RETURNING id
        """),
        {
            "rule_id": str(rule_id),
            "name": body.name,
            "metric": body.metric,
            "operator": body.operator,
            "threshold": body.threshold,
            "duration_polls": body.duration_polls,
            "severity": body.severity,
            "device_id": body.device_id,
            "group_id": body.group_id,
            "site_id": body.site_id,
            "tag_id": body.tag_id,
            "enabled": body.enabled,
        },
    )
    if not result.fetchone():
        raise HTTPException(404, "Alert rule not found")

    # Replace channel associations (ids were checked above, before any write)
    await db.execute(
        text("DELETE FROM alert_rule_channels WHERE rule_id = CAST(:rule_id AS uuid)"),
        {"rule_id": str(rule_id)},
    )
    for ch_id in body.channel_ids:
        await db.execute(
            text("""
                INSERT INTO alert_rule_channels (rule_id, channel_id)
                VALUES (CAST(:rule_id AS uuid), CAST(:channel_id AS uuid))
            """),
            {"rule_id": str(rule_id), "channel_id": ch_id},
        )

    await db.commit()

    try:
        await log_action(
            db,
            tenant_id,
            current_user.user_id,
            "alert_rule_update",
            resource_type="alert_rule",
            resource_id=str(rule_id),
            details={"name": body.name, "metric": body.metric, "severity": body.severity},
        )
    except Exception as exc:
        logger.warning("Audit operation failed (%s)", type(exc).__name__)

    return {
        "id": str(rule_id),
        "name": body.name,
        "metric": body.metric,
        "operator": body.operator,
        "threshold": body.threshold,
        "duration_polls": body.duration_polls,
        "severity": body.severity,
        "enabled": body.enabled,
        "channel_ids": body.channel_ids,
        "site_id": body.site_id,
        "tag_id": body.tag_id,
        "device_id": body.device_id,
        "group_id": body.group_id,
    }


@router.delete(
    "/tenants/{tenant_id}/alert-rules/{rule_id}",
    summary="Delete alert rule",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("5/minute")
async def delete_alert_rule(
    request: Request,
    tenant_id: uuid.UUID,
    rule_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    # Prevent deletion of default rules
    check = await db.execute(
        text("SELECT is_default FROM alert_rules WHERE id = CAST(:id AS uuid)"),
        {"id": str(rule_id)},
    )
    row = check.fetchone()
    if not row:
        raise HTTPException(404, "Alert rule not found")
    if row[0]:
        raise HTTPException(422, "Cannot delete default alert rules. Disable them instead.")

    await db.execute(
        text("DELETE FROM alert_rules WHERE id = CAST(:id AS uuid)"),
        {"id": str(rule_id)},
    )
    await db.commit()

    try:
        await log_action(
            db,
            tenant_id,
            current_user.user_id,
            "alert_rule_delete",
            resource_type="alert_rule",
            resource_id=str(rule_id),
        )
    except Exception as exc:
        logger.warning("Audit operation failed (%s)", type(exc).__name__)


@router.patch(
    "/tenants/{tenant_id}/alert-rules/{rule_id}/toggle",
    summary="Toggle alert rule enabled/disabled",
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def toggle_alert_rule(
    request: Request,
    tenant_id: uuid.UUID,
    rule_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    result = await db.execute(
        text("""
            UPDATE alert_rules SET enabled = NOT enabled
            WHERE id = CAST(:id AS uuid)
            RETURNING id, enabled
        """),
        {"id": str(rule_id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(404, "Alert rule not found")
    await db.commit()

    return {"id": str(row[0]), "enabled": row[1]}


# =========================================================================
# NOTIFICATION CHANNELS CRUD
# =========================================================================


class SMTPTestRequest(BaseModel):
    smtp_host: str
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    smtp_use_tls: bool = False
    from_address: str = "alerts@example.com"
    to_address: str


@router.post(
    "/tenants/{tenant_id}/notification-channels/test-smtp",
    summary="Test SMTP settings before creating a channel",
    dependencies=[require_scope("alerts:write")],
)
async def test_channel_smtp(
    tenant_id: uuid.UUID,
    data: SMTPTestRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Test SMTP settings before creating a channel."""
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    from app.services.email_service import SMTPConfig, send_test_email
    from app.services.notification_service import _delivery_address

    try:
        address = await _delivery_address(
            {
                "tenant_id": tenant_id,
                "channel_type": "email",
                "smtp_host": data.smtp_host,
                "smtp_port": data.smtp_port,
            }
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, "Could not resolve the SMTP server.") from exc

    config = SMTPConfig(
        delivery_address=address,
        host=data.smtp_host,
        port=data.smtp_port,
        user=data.smtp_user,
        password=data.smtp_password,
        use_tls=data.smtp_use_tls,
        from_address=data.from_address,
    )
    result = await send_test_email(data.to_address, config)
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.get(
    "/tenants/{tenant_id}/notification-channels",
    summary="List notification channels for tenant",
    dependencies=[require_scope("alerts:read")],
)
async def list_notification_channels(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        text("""
            SELECT id, tenant_id, name, channel_type,
                   smtp_host, smtp_port, smtp_user, smtp_use_tls,
                   from_address, to_address, webhook_url,
                   created_at, slack_webhook_url
            FROM notification_channels
            ORDER BY created_at DESC
        """)
    )

    # Webhook URLs are secrets.  Writers need them to edit; readers get host
    # only, like the SMTP password which is never returned at all.
    reveal = _mask_url if not _can_write(current_user) else (lambda u: u)

    return [
        {
            "id": str(row[0]),
            "tenant_id": str(row[1]),
            "name": row[2],
            "channel_type": row[3],
            "smtp_host": row[4],
            "smtp_port": row[5],
            "smtp_user": row[6],
            "smtp_use_tls": row[7],
            "from_address": row[8],
            "to_address": row[9],
            "webhook_url": reveal(row[10]),
            "created_at": row[11].isoformat() if row[11] else None,
            "slack_webhook_url": reveal(row[12]),
        }
        for row in result.fetchall()
    ]


@router.post(
    "/tenants/{tenant_id}/notification-channels",
    summary="Create notification channel",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def create_notification_channel(
    request: Request,
    tenant_id: uuid.UUID,
    body: ChannelCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    if body.channel_type not in ("email", "webhook", "slack"):
        raise HTTPException(422, "channel_type must be 'email', 'webhook', or 'slack'")

    channel_id = str(uuid.uuid4())

    from app.services.crypto import encrypt_credentials_transit

    # Encrypt SMTP password via Transit if provided
    encrypted_password_transit = None
    if body.smtp_password:
        encrypted_password_transit = await encrypt_credentials_transit(
            body.smtp_password,
            str(tenant_id),
        )

    await db.execute(
        text("""
            INSERT INTO notification_channels
                (id, tenant_id, name, channel_type, smtp_host, smtp_port,
                 smtp_user, smtp_password_transit, smtp_use_tls, from_address,
                 to_address, webhook_url, slack_webhook_url)
            VALUES
                (CAST(:id AS uuid), CAST(:tenant_id AS uuid),
                 :name, :channel_type, :smtp_host, :smtp_port,
                 :smtp_user, :smtp_password_transit, :smtp_use_tls,
                 :from_address, :to_address, :webhook_url,
                 :slack_webhook_url)
        """),
        {
            "id": channel_id,
            "tenant_id": str(tenant_id),
            "name": body.name,
            "channel_type": body.channel_type,
            "smtp_host": body.smtp_host,
            "smtp_port": body.smtp_port,
            "smtp_user": body.smtp_user,
            "smtp_password_transit": encrypted_password_transit,
            "smtp_use_tls": body.smtp_use_tls,
            "from_address": body.from_address,
            "to_address": body.to_address,
            "webhook_url": body.webhook_url,
            "slack_webhook_url": body.slack_webhook_url,
        },
    )
    await db.commit()
    await _audit_channel(
        db, current_user, tenant_id, "create", channel_id, name=body.name, type=body.channel_type
    )

    return {
        "id": channel_id,
        "tenant_id": str(tenant_id),
        "name": body.name,
        "channel_type": body.channel_type,
        "smtp_host": body.smtp_host,
        "smtp_port": body.smtp_port,
        "smtp_user": body.smtp_user,
        "smtp_use_tls": body.smtp_use_tls,
        "from_address": body.from_address,
        "to_address": body.to_address,
        "webhook_url": body.webhook_url,
        "slack_webhook_url": body.slack_webhook_url,
    }


@router.put(
    "/tenants/{tenant_id}/notification-channels/{channel_id}",
    summary="Update notification channel",
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def update_notification_channel(
    request: Request,
    tenant_id: uuid.UUID,
    channel_id: uuid.UUID,
    body: ChannelUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    if body.channel_type not in ("email", "webhook", "slack"):
        raise HTTPException(422, "channel_type must be 'email', 'webhook', or 'slack'")

    from app.services.crypto import encrypt_credentials_transit

    # Build SET clauses dynamically based on which secrets are provided
    set_parts = [
        "name = :name",
        "channel_type = :channel_type",
        "smtp_host = :smtp_host",
        "smtp_port = :smtp_port",
        "smtp_user = :smtp_user",
        "smtp_use_tls = :smtp_use_tls",
        "from_address = :from_address",
        "to_address = :to_address",
        "webhook_url = :webhook_url",
        "slack_webhook_url = :slack_webhook_url",
    ]
    params: dict[str, Any] = {
        "id": str(channel_id),
        "name": body.name,
        "channel_type": body.channel_type,
        "smtp_host": body.smtp_host,
        "smtp_port": body.smtp_port,
        "smtp_user": body.smtp_user,
        "smtp_use_tls": body.smtp_use_tls,
        "from_address": body.from_address,
        "to_address": body.to_address,
        "webhook_url": body.webhook_url,
        "slack_webhook_url": body.slack_webhook_url,
    }

    if body.smtp_password:
        set_parts.append("smtp_password_transit = :smtp_password_transit")
        params["smtp_password_transit"] = await encrypt_credentials_transit(
            body.smtp_password,
            str(tenant_id),
        )
        # Clear legacy column
        set_parts.append("smtp_password = NULL")

    set_clause = ", ".join(set_parts)
    result = await db.execute(
        text(f"""
            UPDATE notification_channels
            SET {set_clause}
            WHERE id = CAST(:id AS uuid)
            RETURNING id
        """),
        params,
    )

    if not result.fetchone():
        raise HTTPException(404, "Notification channel not found")
    await db.commit()
    await _audit_channel(
        db, current_user, tenant_id, "update", channel_id, name=body.name, type=body.channel_type
    )

    return {
        "id": str(channel_id),
        "name": body.name,
        "channel_type": body.channel_type,
        "smtp_host": body.smtp_host,
        "smtp_port": body.smtp_port,
        "smtp_user": body.smtp_user,
        "smtp_use_tls": body.smtp_use_tls,
        "from_address": body.from_address,
        "to_address": body.to_address,
        "webhook_url": body.webhook_url,
        "slack_webhook_url": body.slack_webhook_url,
    }


@router.delete(
    "/tenants/{tenant_id}/notification-channels/{channel_id}",
    summary="Delete notification channel",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("5/minute")
async def delete_notification_channel(
    request: Request,
    tenant_id: uuid.UUID,
    channel_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    result = await db.execute(
        text("DELETE FROM notification_channels WHERE id = CAST(:id AS uuid) RETURNING name"),
        {"id": str(channel_id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(404, "Notification channel not found")
    await db.commit()
    await _audit_channel(db, current_user, tenant_id, "delete", channel_id, name=row.name)


@router.post(
    "/tenants/{tenant_id}/notification-channels/{channel_id}/test",
    summary="Send test notification via channel",
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("5/minute")
async def test_notification_channel(
    request: Request,
    tenant_id: uuid.UUID,
    channel_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    # Fetch channel as dict for notification_service
    result = await db.execute(
        text("""
            SELECT id, tenant_id, name, channel_type,
                   smtp_host, smtp_port, smtp_user, smtp_password,
                   smtp_use_tls, from_address, to_address,
                   webhook_url, smtp_password_transit,
                   slack_webhook_url
            FROM notification_channels
            WHERE id = CAST(:id AS uuid)
        """),
        {"id": str(channel_id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(404, "Notification channel not found")

    channel = {
        "id": str(row[0]),
        "tenant_id": str(row[1]),
        "name": row[2],
        "channel_type": row[3],
        "smtp_host": row[4],
        "smtp_port": row[5],
        "smtp_user": row[6],
        "smtp_password": row[7],
        "smtp_use_tls": row[8],
        "from_address": row[9],
        "to_address": row[10],
        "webhook_url": row[11],
        "smtp_password_transit": row[12],
        "slack_webhook_url": row[13],
    }

    from app.services.notification_service import send_test_notification

    try:
        success = await send_test_notification(channel)
        if success:
            return {"status": "ok", "message": "Test notification sent successfully"}
        else:
            raise HTTPException(422, "Test notification delivery failed")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            422, "Test notification failed. Verify the receiver and tenant allowlist."
        ) from None


# =========================================================================
# ALERT EVENTS (read + actions)
# =========================================================================


def _alert_time(name: str, written: str) -> datetime:
    """A limit of the time range. It must name its zone: a guessed one moves the range by hours."""
    try:
        at = datetime.fromisoformat(written)
    except ValueError:
        at = None
    if at is None or at.tzinfo is None:
        raise HTTPException(
            422,
            f"{name} must be a date and time with a zone, such as 2026-01-31T14:00:00Z.",
        )
    return at


# One request reads at most this many organizations, this deep into each, for this long.
# Past any of the three the request is refused whole.
FLEET_ALERT_ORGANIZATIONS = 200
FLEET_ALERT_ROWS = 1000
FLEET_ALERT_SECONDS = 10

_ALERT_ORDER = {
    "newest": "ae.fired_at DESC",
    "oldest": "ae.fired_at ASC",
    "severity": "CASE ae.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, ae.fired_at DESC",
    "device": "d.hostname, ae.fired_at DESC",
    "upstream": "COALESCE(parent.hostname, d.hostname), d.hostname, ae.fired_at DESC",
}
# Across organizations a name sorts by its lower-cased form, then as written, both by bytes.
# Only the database lower-cases, and the merge compares what it returned, so the two agree
# whatever the database's locale does with letters outside ASCII.
_SORT_DEVICE = "lower(d.hostname)"
_SORT_UPSTREAM = "lower(COALESCE(parent.hostname, d.hostname))"
_FLEET_ALERT_ORDER = {
    **_ALERT_ORDER,
    "device": f'{_SORT_DEVICE} COLLATE "C", d.hostname COLLATE "C", ae.fired_at DESC',
    "upstream": f'{_SORT_UPSTREAM} COLLATE "C", COALESCE(parent.hostname, d.hostname) COLLATE "C", '
    f'{_SORT_DEVICE} COLLATE "C", d.hostname COLLATE "C", ae.fired_at DESC',
}


def _fleet_alert_key(order: str):
    """The same order as _FLEET_ALERT_ORDER, for rows already read from several organizations."""

    def key(row: dict[str, Any]):
        fired = datetime.fromisoformat(row["fired_at"]).timestamp()
        host = row["device_hostname"]
        named = (host is None, row["sort_device"] or "", host or "")
        if order == "oldest":
            return (fired, row["id"])
        if order == "severity":
            return ({"critical": 0, "warning": 1}.get(row["severity"], 2), -fired, row["id"])
        if order == "device":
            return (*named, -fired, row["id"])
        if order == "upstream":
            parent = host if row["upstream_name"] is None else row["upstream_name"]
            return (
                parent is None,
                row["sort_upstream"] or "",
                parent or "",
                *named,
                -fired,
                row["id"],
            )
        return (-fired, row["id"])

    return key


async def _alert_page(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    sort: str,
    limit: int,
    offset: int,
    sort_names: bool = False,
    acknowledged: Optional[bool],
    q: Optional[str],
    alert_status: Optional[str],
    severity: Optional[str],
    device_id: Optional[str],
    rule_id: Optional[str],
    start_date: Optional[datetime],
    end_date: Optional[datetime],
) -> tuple[int, list[dict[str, Any]]]:
    """One organization's matching alerts. The caller has set that organization's context."""
    filters = ["ae.tenant_id = :tenant"]
    params: dict[str, Any] = {"tenant": tenant_id}
    if acknowledged is not None:
        filters.append(
            "ae.acknowledged_at IS NOT NULL" if acknowledged else "ae.acknowledged_at IS NULL"
        )
    if q:
        filters.append(
            "strpos(lower(concat_ws(' ', d.hostname, ar.name, s.name, ae.message)), lower(:q)) > 0"
        )
        params["q"] = q
    joins = """
        FROM alert_events ae
        LEFT JOIN devices d ON d.id = ae.device_id AND d.tenant_id = ae.tenant_id
        LEFT JOIN alert_rules ar ON ar.id = ae.rule_id AND ar.tenant_id = ae.tenant_id
        LEFT JOIN sites s ON s.id = d.site_id AND s.tenant_id = ae.tenant_id
    """

    if alert_status:
        filters.append(f"{ALERT_STATUS} = :status")
        params["status"] = alert_status
    if severity:
        filters.append("ae.severity = :severity")
        params["severity"] = severity
    if device_id:
        filters.append("ae.device_id = CAST(:device_id AS uuid)")
        params["device_id"] = device_id
    if rule_id:
        filters.append("ae.rule_id = CAST(:rule_id AS uuid)")
        params["rule_id"] = rule_id
    if start_date:
        filters.append("ae.fired_at >= CAST(:start_date AS timestamptz)")
        params["start_date"] = start_date
    if end_date:
        filters.append("ae.fired_at <= CAST(:end_date AS timestamptz)")
        params["end_date"] = end_date

    where = " AND ".join(filters)
    # Get total count
    count_result = await db.execute(
        text(f"SELECT COUNT(*) {joins} WHERE {where}"),
        params,
    )
    total = count_result.scalar() or 0

    # Get page of results with device hostname and rule name
    result = await db.execute(
        text(f"""
            SELECT ae.id, ae.rule_id, ae.device_id, ae.tenant_id,
                   {ALERT_STATUS} AS status, ae.severity, ae.metric, ae.value,
                   ae.threshold, ae.message, ae.is_flapping,
                   ae.acknowledged_at, ae.silenced_until,
                   ae.fired_at, ae.resolved_at,
                   d.hostname AS device_hostname,
                   ar.name AS rule_name, u.name, s.name, parent.hostname, parent.id,
                   {_SORT_DEVICE}, {_SORT_UPSTREAM},
                   (SELECT l.incident_id FROM incident_alerts l
                    WHERE l.tenant_id=ae.tenant_id AND l.alert_id=ae.id)
            {joins}
            LEFT JOIN LATERAL (
                SELECT peer.device_id FROM vpn_targets vt
                JOIN vpn_peers peer ON peer.id=vt.peer_id AND peer.tenant_id=ae.tenant_id
                WHERE vt.tenant_id=ae.tenant_id AND vt.device_id=d.id AND peer.is_enabled
                ORDER BY peer.id LIMIT 1
            ) gateway ON true
            LEFT JOIN devices parent ON parent.id=COALESCE(gateway.device_id,d.upstream_id)
                AND parent.tenant_id=ae.tenant_id
            LEFT JOIN users u ON u.id = ae.acknowledged_by AND u.tenant_id = ae.tenant_id
            WHERE {where}
            ORDER BY {sort}, ae.id
            LIMIT :limit OFFSET :offset
        """),
        {**params, "limit": limit, "offset": offset},
    )

    items = [
        {
            "id": str(row[0]),
            "rule_id": str(row[1]) if row[1] else None,
            "device_id": str(row[2]),
            "tenant_id": str(row[3]),
            "status": row[4],
            "severity": row[5],
            "metric": row[6],
            "value": float(row[7]) if row[7] is not None else None,
            "threshold": float(row[8]) if row[8] is not None else None,
            "message": row[9],
            "is_flapping": row[10],
            "acknowledged_at": row[11].isoformat() if row[11] else None,
            "silenced_until": row[12].isoformat() if row[12] else None,
            "fired_at": row[13].isoformat() if row[13] else None,
            "resolved_at": row[14].isoformat() if row[14] else None,
            "device_hostname": row[15],
            "rule_name": row[16],
            "acknowledged_by_name": row[17],
            "site_name": row[18],
            "upstream_name": row[19],
            "upstream_id": str(row[20]) if row[20] else None,
            "incident_id": str(row[23]) if row[23] else None,
            **({"sort_device": row[21], "sort_upstream": row[22]} if sort_names else {}),
        }
        for row in result.fetchall()
    ]
    return total, items


@router.get(
    "/tenants/{tenant_id}/alerts",
    summary="List alert events with filtering and pagination",
    dependencies=[require_scope("alerts:read")],
)
async def list_alerts(
    tenant_id: uuid.UUID,
    acknowledged: Optional[bool] = Query(None),
    q: Optional[str] = Query(None, max_length=120),
    order: str = Query("newest", pattern="^(newest|oldest|severity|device|upstream)$"),
    alert_status: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    device_id: Optional[str] = Query(None),
    rule_id: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)

    total, items = await _alert_page(
        db,
        tenant_id,
        sort=_ALERT_ORDER[order],
        limit=per_page,
        offset=(page - 1) * per_page,
        acknowledged=acknowledged,
        q=q,
        alert_status=alert_status,
        severity=severity,
        device_id=device_id,
        rule_id=rule_id,
        start_date=_alert_time("start_date", start_date) if start_date else None,
        end_date=_alert_time("end_date", end_date) if end_date else None,
    )

    return {
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page,
    }


@router.get(
    "/fleet/alerts",
    summary="List alert events across organizations, for a super admin signed in in person",
)
async def list_fleet_alerts(
    tenant_id: Optional[uuid.UUID] = None,
    acknowledged: Optional[bool] = Query(None),
    q: Optional[str] = Query(None, max_length=120),
    order: str = Query("newest", pattern="^(newest|oldest|severity|device|upstream)$"),
    alert_status: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    device_id: Optional[str] = Query(None),
    rule_id: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
    current_user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Each organization is read in its own context. No scope is declared, so no key may call this.

    One organization is its own list. Several are merged, and there device and upstream names
    are ordered without regard to case: by the lower-cased name, then by the name as written.
    """
    denied = HTTPException(status.HTTP_403_FORBIDDEN, "Super admin access required.")
    if not current_user.is_super_admin:
        raise denied
    depth = page * per_page
    if depth > FLEET_ALERT_ROWS:
        raise HTTPException(
            422,
            f"This list stops at row {FLEET_ALERT_ROWS}. Narrow the filters to see further.",
        )
    filters = dict(
        acknowledged=acknowledged,
        q=q,
        alert_status=alert_status,
        severity=severity,
        device_id=device_id,
        rule_id=rule_id,
        start_date=_alert_time("start_date", start_date) if start_date else None,
        end_date=_alert_time("end_date", end_date) if end_date else None,
    )
    total, items = 0, []
    try:
        async with asyncio.timeout(FLEET_ALERT_SECONDS):
            # The session may outlive a change of role. Read what is stored now.
            stored = await db.scalar(
                text("SELECT role FROM users WHERE id = :id AND is_active"),
                {"id": current_user.user_id},
            )
            if stored != "super_admin":
                raise denied
            organizations = (
                await db.execute(
                    text("""
                        SELECT id, name FROM tenants
                        WHERE CAST(:only AS uuid) IS NULL OR id = CAST(:only AS uuid)
                        ORDER BY id LIMIT :most
                    """),
                    {
                        "only": str(tenant_id) if tenant_id else None,
                        "most": FLEET_ALERT_ORGANIZATIONS + 1,
                    },
                )
            ).all()
            if tenant_id and not organizations:
                raise HTTPException(404, "Organization not found")
            if len(organizations) > FLEET_ALERT_ORGANIZATIONS:
                raise HTTPException(
                    422,
                    f"There are more than {FLEET_ALERT_ORGANIZATIONS} organizations. "
                    "Choose an organization.",
                )
            one = len(organizations) == 1
            for organization in organizations:
                await set_tenant_context(db, str(organization.id))
                # One organization is its own list. Several are merged from the top of each.
                count, rows = await _alert_page(
                    db,
                    organization.id,
                    sort=(_ALERT_ORDER if one else _FLEET_ALERT_ORDER)[order],
                    limit=per_page if one else depth,
                    offset=(page - 1) * per_page if one else 0,
                    sort_names=not one,
                    **filters,
                )
                total += count
                items += [{**row, "tenant_name": organization.name} for row in rows]
            await set_tenant_context(db, "super_admin")
    except TimeoutError as exc:
        raise HTTPException(
            504, "Reading alerts for every organization timed out. Choose an organization."
        ) from exc
    if not one:
        items = sorted(items, key=_fleet_alert_key(order))[depth - per_page : depth]
        for row in items:
            del row["sort_device"], row["sort_upstream"]
    return {"items": items, "total": total, "page": page, "per_page": per_page}


@router.get(
    "/tenants/{tenant_id}/alerts/active-count",
    summary="Get count of active (firing) alerts for nav badge",
    dependencies=[require_scope("alerts:read")],
)
async def get_active_alert_count(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        text(f"""
            SELECT COUNT(*) FROM alert_events ae
            WHERE ae.tenant_id=:tenant AND NOT {held("ae")} AND status = 'firing'
              AND resolved_at IS NULL
              AND (silenced_until IS NULL OR silenced_until < NOW())
        """),
        {"tenant": tenant_id},
    )
    count = result.scalar() or 0
    return {"count": count}


@router.post(
    "/tenants/{tenant_id}/alerts/{alert_id}/acknowledge",
    summary="Acknowledge an active alert",
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def acknowledge_alert(
    request: Request,
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    result = await db.execute(
        text("""
            UPDATE alert_events
            SET acknowledged_at = NOW(), acknowledged_by = CAST(:user_id AS uuid)
            WHERE id = CAST(:id AS uuid)
            RETURNING id
        """),
        {"id": str(alert_id), "user_id": str(current_user.user_id)},
    )
    if not result.fetchone():
        raise HTTPException(404, "Alert not found")
    await db.commit()

    return {"status": "ok", "message": "Alert acknowledged"}


@router.post(
    "/tenants/{tenant_id}/alerts/{alert_id}/silence",
    summary="Silence an alert for a specified duration",
    dependencies=[require_scope("alerts:write")],
)
@limiter.limit("20/minute")
async def silence_alert(
    request: Request,
    tenant_id: uuid.UUID,
    alert_id: uuid.UUID,
    body: SilenceRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _check_tenant_access(current_user, tenant_id, db)
    _require_write(current_user)

    if body.duration_minutes < 1:
        raise HTTPException(422, "duration_minutes must be at least 1")

    result = await db.execute(
        text("""
            UPDATE alert_events
            SET silenced_until = NOW() + (:minutes || ' minutes')::interval
            WHERE id = CAST(:id AS uuid)
            RETURNING id
        """),
        {"id": str(alert_id), "minutes": str(body.duration_minutes)},
    )
    if not result.fetchone():
        raise HTTPException(404, "Alert not found")
    await db.commit()

    return {"status": "ok", "message": f"Alert silenced for {body.duration_minutes} minutes"}


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/alerts",
    summary="List alerts for a specific device",
    dependencies=[require_scope("alerts:read")],
)
async def list_device_alerts(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    alert_status: Optional[str] = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)

    filters = ["ae.tenant_id=:tenant", "ae.device_id = CAST(:device_id AS uuid)"]
    params: dict[str, Any] = {"tenant": tenant_id, "device_id": str(device_id)}

    if alert_status:
        filters.append(f"{ALERT_STATUS} = :status")
        params["status"] = alert_status

    where = " AND ".join(filters)
    offset = (page - 1) * per_page

    count_result = await db.execute(
        text(f"SELECT COUNT(*) FROM alert_events ae WHERE {where}"),
        params,
    )
    total = count_result.scalar() or 0

    result = await db.execute(
        text(f"""
            SELECT ae.id, ae.rule_id, ae.device_id, ae.tenant_id,
                   {ALERT_STATUS} AS status, ae.severity, ae.metric, ae.value,
                   ae.threshold, ae.message, ae.is_flapping,
                   ae.acknowledged_at, ae.silenced_until,
                   ae.fired_at, ae.resolved_at,
                   ar.name AS rule_name
            FROM alert_events ae
            LEFT JOIN alert_rules ar ON ar.id = ae.rule_id
            WHERE {where}
            ORDER BY ae.fired_at DESC
            LIMIT :limit OFFSET :offset
        """),
        {**params, "limit": per_page, "offset": offset},
    )

    items = [
        {
            "id": str(row[0]),
            "rule_id": str(row[1]) if row[1] else None,
            "device_id": str(row[2]),
            "tenant_id": str(row[3]),
            "status": row[4],
            "severity": row[5],
            "metric": row[6],
            "value": float(row[7]) if row[7] is not None else None,
            "threshold": float(row[8]) if row[8] is not None else None,
            "message": row[9],
            "is_flapping": row[10],
            "acknowledged_at": row[11].isoformat() if row[11] else None,
            "silenced_until": row[12].isoformat() if row[12] else None,
            "fired_at": row[13].isoformat() if row[13] else None,
            "resolved_at": row[14].isoformat() if row[14] else None,
            "rule_name": row[15],
        }
        for row in result.fetchall()
    ]

    return {
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page,
    }
