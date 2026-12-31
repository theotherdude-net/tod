"""Live maintenance projection. Callers supply static SQL column names only."""

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal

IDENTITY_METRICS = ("certificate_changed", "ssh_host_key_changed")


def covered(tenant: str, device: str) -> str:
    return f"""EXISTS (SELECT 1 FROM maintenance_windows mw
        WHERE mw.tenant_id={tenant} AND mw.suppress_alerts
        AND mw.start_at <= now() AND now() < mw.end_at
        AND (mw.device_ids='[]'::jsonb OR mw.device_ids @> jsonb_build_array(CAST({device} AS text))))"""


def held(alias: str) -> str:
    return f"""(COALESCE({alias}.metric,'') NOT IN {IDENTITY_METRICS}
        AND {covered(alias + ".tenant_id", alias + ".device_id")})"""


ALERT_STATUS = f"""CASE WHEN ae.status='firing' AND ae.resolved_at IS NULL
    AND {held("ae")} THEN 'maintenance' ELSE ae.status END"""


async def in_maintenance(tenant_id, device_id):
    # Only called on transitions, never per sample. Avoid stale cache at boundaries.
    async with AdminAsyncSessionLocal() as db:
        return await db.scalar(
            text("SELECT " + covered("CAST(:tenant AS uuid)", ":device")),
            {"tenant": tenant_id, "device": str(device_id)},
        )
