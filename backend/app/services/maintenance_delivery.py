"""Deliver only incidents first raised under maintenance and still open at release."""

import asyncio
import logging
from uuid import UUID

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services import alert_evaluator as evaluator
from app.services.maintenance import held
from app.services.notification_service import dispatch_notifications

logger = logging.getLogger(__name__)

# Lock the transition until its successful channel IDs are saved. A concurrent
# recovery then sees the actual recipients, even with multiple API workers.
_NEXT = text(f"""
    SELECT a.id,a.device_id,a.tenant_id,a.rule_id,a.metric,a.severity,a.status,
           a.fired_at,a.resolved_at,a.message,a.value,a.threshold,a.maintenance_sent,
           coalesce((SELECT max(w.end_at) FROM maintenance_windows w
                     WHERE w.tenant_id=a.tenant_id AND w.suppress_alerts
                       AND w.end_at BETWEEN a.fired_at AND now()
                       AND (w.device_ids='[]'::jsonb OR w.device_ids @> jsonb_build_array(a.device_id::text))),
                    least(a.maintenance_end,now())) AS ended,now() AS checked_at,
           d.hostname,d.proxmox_alerts,r.enabled
    FROM alert_events a JOIN devices d ON d.id=a.device_id AND d.tenant_id=a.tenant_id
    LEFT JOIN alert_rules r ON r.id=a.rule_id AND r.tenant_id=a.tenant_id
    WHERE a.maintenance_due<=now() AND NOT {held("a")}
      AND (a.silenced_until IS NULL OR a.silenced_until<=now())
    ORDER BY a.maintenance_due LIMIT 1 FOR UPDATE OF a SKIP LOCKED
""")


async def _channels(row):
    tenant, device = str(row["tenant_id"]), str(row["device_id"])
    metric, rule = row["metric"], row["rule_id"]
    if rule and not row["enabled"]:
        return []
    if metric == "offline" and await evaluator._vpn_parent_firing(device, tenant):
        return []
    if rule:
        linked = await evaluator._get_channels_for_rule(str(rule))
        if linked or metric != "offline":
            return linked
    if metric == "proxmox_guest_stopped":
        if not row["proxmox_alerts"]:
            return []
        return [
            c
            for c in await evaluator._get_channels_for_tenant(tenant)
            if c["channel_type"] in ("email", "webhook")
        ]
    if metric == "offline" or metric.startswith(("unifi_offline:", "agent:")):
        return await evaluator._get_channels_for_tenant(tenant)
    return []


def _event(row):
    end = row["resolved_at"] or row["checked_at"]
    duration = str(end - row["fired_at"]).split(".")[0]
    if row["status"] == "resolved":
        message = f"{row['metric']} recovered after {duration}"
    else:
        message = f"{row['message']} (open {duration}, maintenance ended {row['ended']:%Y-%m-%d %H:%M:%S %Z})"
    return dict(
        id=str(row["id"]),
        device_id=str(row["device_id"]),
        tenant_id=str(row["tenant_id"]),
        status=row["status"],
        metric=row["metric"],
        severity=row["severity"],
        message=message,
        fired_at=row["fired_at"].isoformat(),
        value=float(row["value"]) if row["value"] is not None else None,
        threshold=float(row["threshold"]) if row["threshold"] is not None else None,
    )


async def process_one():
    async with AdminAsyncSessionLocal.begin() as db:
        row = (await db.execute(_NEXT)).mappings().first()
        if not row:
            return False
        sent = {str(i) for i in row["maintenance_sent"]}
        resolving = row["status"] == "resolved"
        channels = [c for c in await _channels(row) if (str(c["id"]) in sent) == resolving]
        delivered = set()
        if channels:
            delivered = await dispatch_notifications(_event(row), channels, row["hostname"])
        await db.execute(
            text("""
            UPDATE alert_events SET maintenance_sent=CAST(:sent AS uuid[]),
                maintenance_due=CASE WHEN :retry THEN now()+interval '5 minutes' END
            WHERE id=:id
        """),
            dict(
                id=row["id"],
                sent=[UUID(i) for i in sent | delivered],
                retry=not resolving and len(delivered) < len(channels),
            ),
        )
    return True


async def monitor():
    while True:
        try:
            if await process_one():
                continue
        except Exception as error:
            logger.warning("Maintenance delivery failed (%s)", type(error).__name__)
        await asyncio.sleep(3)
