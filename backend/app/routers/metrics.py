"""
Metrics API endpoints for querying TimescaleDB hypertables.

All device-scoped routes are tenant-scoped under
/api/tenants/{tenant_id}/devices/{device_id}/metrics/*.
Fleet summary endpoints are under /api/tenants/{tenant_id}/fleet/summary
and /api/fleet/summary (super_admin cross-tenant).

RLS is enforced via get_db() — the app_user engine applies tenant filtering
automatically based on the SET LOCAL app.current_tenant context.

All endpoints require authentication (get_current_user) and enforce
tenant access via _check_tenant_access.
"""

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.services.maintenance import covered
from app.services.traffic_rollups import PEAK_COVERAGE, PEAK_SQL, chart_sql

from app.database import get_admin_db, get_db, set_tenant_context
from app.middleware.rbac import require_scope, require_human
from app.services.fleet_day import fleet_day
from app.services.fleet_workspace import Workspace, workspace
from app.services.incident_page import attention
from app.middleware.tenant_context import _check_device_tenant_access as _check_tenant_access
from app.middleware.tenant_context import CurrentUser, get_current_user

router = APIRouter(tags=["metrics"])


def _bucket_for_range(start: datetime, end: datetime) -> timedelta:
    """
    Select an appropriate time_bucket size based on the requested time range.

    Shorter ranges get finer granularity; longer ranges get coarser buckets
    to keep result sets manageable.

    Returns a timedelta because asyncpg requires a Python timedelta (not a
    string interval literal) when binding the first argument of time_bucket().
    """
    delta = end - start
    hours = delta.total_seconds() / 3600
    if hours <= 1:
        return timedelta(minutes=1)
    elif hours <= 6:
        return timedelta(minutes=5)
    elif hours <= 24:
        return timedelta(minutes=15)
    elif hours <= 168:  # 7 days
        return timedelta(hours=1)
    elif hours <= 720:  # 30 days
        return timedelta(hours=6)
    else:
        return timedelta(days=1)


# ---------------------------------------------------------------------------
# Health metrics
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/health",
    summary="Time-bucketed health metrics (CPU, memory, disk, temperature)",
    dependencies=[require_scope("devices:read")],
)
async def device_health_metrics(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    start: datetime = Query(..., description="Start of time range (ISO format)"),
    end: datetime = Query(..., description="End of time range (ISO format)"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """
    Return time-bucketed CPU, memory, disk, and temperature metrics for a device.

    Bucket size adapts automatically to the requested time range.
    """
    await _check_tenant_access(current_user, tenant_id, db)
    bucket = _bucket_for_range(start, end)

    result = await db.execute(
        text("""
            SELECT
                time_bucket(:bucket, time) AS bucket,
                avg(cpu_load)::smallint AS avg_cpu,
                max(cpu_load)::smallint AS max_cpu,
                avg(CASE WHEN total_memory > 0
                    THEN round((1 - free_memory::float / total_memory) * 100)
                    ELSE NULL END)::smallint AS avg_mem_pct,
                avg(CASE WHEN total_disk > 0
                    THEN round((1 - free_disk::float / total_disk) * 100)
                    ELSE NULL END)::smallint AS avg_disk_pct,
                avg(temperature)::smallint AS avg_temp
            FROM health_metrics
            WHERE device_id = :device_id
              AND time >= :start AND time < :end
            GROUP BY bucket
            ORDER BY bucket ASC
        """),
        {"bucket": bucket, "device_id": str(device_id), "start": start, "end": end},
    )
    rows = result.mappings().all()
    if not rows:
        rows = (
            (
                await db.execute(
                    text("""
        SELECT time_bucket(:bucket,observed_at) AS bucket,
        avg((payload#>>'{sample,cpu_percent}')::float) avg_cpu,
        max((payload#>>'{sample,cpu_percent}')::float) max_cpu,
        avg((payload#>>'{sample,memory_percent}')::float) avg_mem_pct,
        NULL AS avg_disk_pct, NULL AS avg_temp
        FROM integration_observations WHERE provider='unifi' AND tenant_id=:tenant
        AND payload->>'linked_device'=:device AND observed_at>=:start AND observed_at<:end
        GROUP BY 1 ORDER BY 1"""),
                    dict(
                        bucket=bucket, tenant=tenant_id, device=str(device_id), start=start, end=end
                    ),
                )
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Interface traffic metrics
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/interfaces",
    summary="Time-bucketed interface bandwidth metrics (bps from cumulative byte deltas)",
    dependencies=[require_scope("devices:read")],
)
async def device_interface_metrics(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    start: datetime = Query(..., description="Start of time range (ISO format)"),
    end: datetime = Query(..., description="End of time range (ISO format)"),
    interface: Optional[str] = Query(None, description="Filter to a specific interface name"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """
    Return time-bucketed interface traffic metrics for a device.

    Bandwidth (bps) is computed from raw cumulative byte counters using
    SQL LAG() window functions — no poller-side state is required.
    Counter wraps (rx_bytes < prev_rx) are treated as NULL to avoid
    incorrect spikes.
    """
    await _check_tenant_access(current_user, tenant_id, db)
    bucket = _bucket_for_range(start, end)

    # Build interface filter clause conditionally.
    # The interface name is passed as a bind parameter — never interpolated
    # into the SQL string — so this is safe from SQL injection.
    interface_filter = "AND interface = :interface" if interface else ""

    sql = f"""
        WITH ordered AS (
            SELECT
                time,
                interface,
                rx_bytes,
                tx_bytes,
                LAG(rx_bytes) OVER (PARTITION BY interface ORDER BY time) AS prev_rx,
                LAG(tx_bytes) OVER (PARTITION BY interface ORDER BY time) AS prev_tx,
                EXTRACT(EPOCH FROM time - LAG(time) OVER (PARTITION BY interface ORDER BY time)) AS dt
            FROM interface_metrics
            WHERE device_id = :device_id
              AND time >= :start AND time < :end
              {interface_filter}
        ),
        with_bps AS (
            SELECT
                time,
                interface,
                rx_bytes,
                tx_bytes,
                CASE WHEN rx_bytes >= prev_rx AND dt > 0
                    THEN ((rx_bytes - prev_rx) * 8 / dt)::bigint
                    ELSE NULL END AS rx_bps,
                CASE WHEN tx_bytes >= prev_tx AND dt > 0
                    THEN ((tx_bytes - prev_tx) * 8 / dt)::bigint
                    ELSE NULL END AS tx_bps
            FROM ordered
            WHERE prev_rx IS NOT NULL
        )
        SELECT
            time_bucket(:bucket, time) AS bucket,
            interface,
            avg(rx_bps)::bigint AS avg_rx_bps,
            avg(tx_bps)::bigint AS avg_tx_bps,
            max(rx_bps)::bigint AS max_rx_bps,
            max(tx_bps)::bigint AS max_tx_bps
        FROM with_bps
        WHERE rx_bps IS NOT NULL
        GROUP BY bucket, interface
        ORDER BY interface, bucket ASC
    """

    params: dict[str, Any] = {
        "bucket": bucket,
        "device_id": str(device_id),
        "start": start,
        "end": end,
    }
    if bucket >= timedelta(minutes=15) and end - start <= timedelta(days=7):
        sql = chart_sql(interface_filter)
        params["tenant_id"] = tenant_id
    if interface:
        params["interface"] = interface

    result = await db.execute(text(sql), params)
    rows = list(result.mappings().all())
    if interface in (None, "UniFi uplink", "Proxmox network"):
        # Controller samples already contain rates. Keep cluster and resource IDs paired.
        result = await db.execute(
            text("""
            WITH samples AS (
                SELECT observed_at, payload, 'UniFi uplink' AS interface
                FROM integration_observations
                WHERE provider='unifi' AND tenant_id=:tenant AND payload->>'linked_device'=:device
                  AND observed_at>=:start AND observed_at<:end
                UNION ALL
                SELECT o.observed_at, o.payload, 'Proxmox network'
                FROM devices d JOIN integration_observations o
                  ON o.tenant_id=d.tenant_id AND o.provider='proxmox'
                 AND o.integration_id=d.proxmox_id AND o.site_id=d.proxmox_id
                 AND o.subject=CAST(d.proxmox_source_id AS text)
                WHERE d.tenant_id=:tenant AND d.id=:device_id
                  AND d.device_type='proxmox' AND o.observed_at>=:start AND o.observed_at<:end
            ), rates AS (
                SELECT observed_at, interface, (payload#>>'{sample,rx_bps}')::float AS rx,
                       (payload#>>'{sample,tx_bps}')::float AS tx
                FROM samples WHERE CAST(:name AS text) IS NULL OR interface=:name
            )
            SELECT time_bucket(:bucket,observed_at) AS bucket, interface,
                   avg(rx) avg_rx_bps, avg(tx) avg_tx_bps, max(rx) max_rx_bps, max(tx) max_tx_bps
            FROM rates GROUP BY 1,2 HAVING interface='UniFi uplink' OR count(rx)+count(tx)>0
            ORDER BY 2,1"""),
            dict(**params, tenant=tenant_id, device=str(device_id), name=interface),
        )
        rows.extend(result.mappings().all())
    labels = await db.scalar(
        text("""SELECT p.profile_data FROM devices d
        JOIN snmp_profiles p ON p.id=d.snmp_profile_id AND p.tenant_id=d.tenant_id
        WHERE d.id=:device AND d.tenant_id=:tenant"""),
        dict(device=device_id, tenant=tenant_id),
    )
    profile = labels if isinstance(labels, dict) else {}
    labels = profile.get("interface_labels") or {}
    selected = profile.get("supplemental_ports", profile.get("selected_interfaces"))
    if not interface and isinstance(selected, dict):
        rows = [
            r
            for r in rows
            if r["interface"] in selected
            or r["interface"] == "UniFi uplink"
            or r["interface"].startswith("Remote ")
        ]
    return [
        dict(
            row,
            label=labels.get(row["interface"])
            if isinstance(labels.get(row["interface"]), str)
            else None,
        )
        for row in rows
    ]


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/interfaces/unifi",
    summary="Latest reported UniFi ports and radios",
    dependencies=[require_scope("devices:read")],
)
async def unifi_interfaces(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any] | None:
    await _check_tenant_access(current_user, tenant_id, db)
    result = await db.execute(
        text("""SELECT observed_at, payload->'interfaces' AS interfaces,
                       payload->'sample'->'radios' AS retries
                FROM integration_observations
                WHERE provider='unifi' AND tenant_id=:tenant
                  AND payload->>'linked_device'=:device
                  AND jsonb_typeof(payload->'interfaces')='object'
                ORDER BY observed_at DESC LIMIT 1"""),
        dict(tenant=tenant_id, device=str(device_id)),
    )
    row = result.mappings().first()
    if not row:
        return None
    mapping = await db.scalar(
        text("""SELECT p.profile_data->'supplemental_ports'
                FROM devices d JOIN snmp_profiles p
                ON p.id=d.snmp_profile_id AND p.tenant_id=d.tenant_id
                WHERE d.id=:device AND d.tenant_id=:tenant AND d.device_type='snmp'"""),
        dict(device=device_id, tenant=tenant_id),
    )
    if isinstance(mapping, dict):
        names = {idx: name for name, idx in mapping.items() if type(idx) is int and idx > 0}
        for port in row["interfaces"].get("ports", []):
            port["snmp_name"] = names.get(port["idx"])
    return dict(observed_at=row["observed_at"], retries=row["retries"] or [], **row["interfaces"])


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/interfaces/list",
    summary="List distinct interface names for a device",
    dependencies=[require_scope("devices:read")],
)
async def device_interface_list(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[str]:
    """Return distinct interface names seen in interface_metrics for a device.

    Reads the week that ends at the device's newest sample, not the whole
    retention period, so an offline device still lists its interfaces.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        text("""
            SELECT DISTINCT interface
            FROM interface_metrics
            WHERE device_id = :device_id
              AND time >= (
                  SELECT max(time) FROM interface_metrics WHERE device_id = :device_id
              ) - INTERVAL '7 days'
            ORDER BY interface
        """),
        {"device_id": str(device_id)},
    )
    rows = result.scalars().all()
    if await db.scalar(
        text("""SELECT EXISTS(SELECT 1 FROM integration_observations
        WHERE provider='unifi' AND tenant_id=:tenant AND payload->>'linked_device'=:device)"""),
        dict(tenant=tenant_id, device=str(device_id)),
    ):
        return [*rows, "UniFi uplink"]
    return list(rows)


# ---------------------------------------------------------------------------
# Wireless metrics
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/wireless",
    summary="Time-bucketed wireless metrics (clients, signal, CCQ)",
    dependencies=[require_scope("devices:read")],
)
async def device_wireless_metrics(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    start: datetime = Query(..., description="Start of time range (ISO format)"),
    end: datetime = Query(..., description="End of time range (ISO format)"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return time-bucketed wireless metrics per interface for a device."""
    await _check_tenant_access(current_user, tenant_id, db)
    bucket = _bucket_for_range(start, end)

    result = await db.execute(
        text("""
            SELECT
                time_bucket(:bucket, time) AS bucket,
                interface,
                avg(client_count)::smallint AS avg_clients,
                max(client_count)::smallint AS max_clients,
                avg(avg_signal)::smallint AS avg_signal,
                avg(ccq)::smallint AS avg_ccq,
                max(frequency) AS frequency
            FROM wireless_metrics
            WHERE device_id = :device_id
              AND time >= :start AND time < :end
            GROUP BY bucket, interface
            ORDER BY interface, bucket ASC
        """),
        {"bucket": bucket, "device_id": str(device_id), "start": start, "end": end},
    )
    rows = result.mappings().all()
    return [dict(row) for row in rows]


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/wireless/latest",
    summary="Latest wireless stats per interface (not time-bucketed)",
    dependencies=[require_scope("devices:read")],
)
async def device_wireless_latest(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return the most recent wireless reading per interface for a device."""
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        text("""
            SELECT DISTINCT ON (interface)
                interface, client_count, avg_signal, ccq, frequency, time
            FROM wireless_metrics
            WHERE device_id = :device_id
              AND time >= (
                  SELECT max(time) FROM wireless_metrics WHERE device_id = :device_id
              ) - INTERVAL '7 days'
            ORDER BY interface, time DESC
        """),
        {"device_id": str(device_id)},
    )
    rows = result.mappings().all()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# SNMP custom metrics
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/snmp",
    summary="Time-bucketed custom SNMP metrics",
    dependencies=[require_scope("devices:read")],
)
async def device_snmp_metrics(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    start: datetime = Query(..., description="Start of time range (ISO format)"),
    end: datetime = Query(..., description="End of time range (ISO format)"),
    metric_name: Optional[str] = Query(None, description="Filter to specific metric name"),
    metric_group: Optional[str] = Query(None, description="Filter to specific metric group"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return time-bucketed custom SNMP metrics for a device.

    Supports optional filtering by metric_name and metric_group.
    Numeric values are aggregated (avg, min, max); text values return
    the most recent value per bucket.
    """
    await _check_tenant_access(current_user, tenant_id, db)
    bucket = _bucket_for_range(start, end)

    # Build optional filters
    filters = ""
    if metric_name:
        filters += " AND metric_name = :metric_name"
    if metric_group:
        filters += " AND metric_group = :metric_group"

    sql = f"""
        SELECT
            time_bucket(:bucket, time) AS bucket,
            metric_name,
            metric_group,
            oid,
            index_value,
            avg(value_numeric) AS avg_value,
            max(value_numeric) AS max_value,
            min(value_numeric) AS min_value,
            (array_agg(value_text ORDER BY time DESC))[1] AS last_text_value
        FROM snmp_metrics
        WHERE device_id = :device_id
          AND time >= :start AND time < :end
          {filters}
        GROUP BY bucket, metric_name, metric_group, oid, index_value
        ORDER BY metric_name, index_value, bucket ASC
    """

    params: dict[str, Any] = {
        "bucket": bucket,
        "device_id": str(device_id),
        "start": start,
        "end": end,
    }
    if metric_name:
        params["metric_name"] = metric_name
    if metric_group:
        params["metric_group"] = metric_group

    result = await db.execute(text(sql), params)
    rows = result.mappings().all()
    return [dict(row) for row in rows]


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/snmp/names",
    summary="List distinct SNMP metric names for a device",
    dependencies=[require_scope("devices:read")],
)
async def device_snmp_metric_names(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, str]]:
    """Return distinct (metric_name, metric_group) pairs for a device.

    Used by the frontend to populate metric selection dropdowns.
    """
    await _check_tenant_access(current_user, tenant_id, db)
    result = await db.execute(
        text("""
            SELECT DISTINCT metric_name, metric_group
            FROM snmp_metrics
            WHERE device_id = :device_id
              AND time >= (
                  SELECT max(time) FROM snmp_metrics WHERE device_id = :device_id
              ) - INTERVAL '7 days'
            ORDER BY metric_group, metric_name
        """),
        {"device_id": str(device_id)},
    )
    rows = result.mappings().all()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Sparkline
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/metrics/sparkline",
    summary="Last 12 health readings for sparkline display",
    dependencies=[require_scope("devices:read")],
)
async def device_sparkline(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """
    Return the last 12 CPU readings (in chronological order) for sparkline
    display in the fleet table.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        text("""
            SELECT cpu_load, time
            FROM (
                SELECT cpu_load, time
                FROM health_metrics
                WHERE device_id = :device_id
                ORDER BY time DESC
                LIMIT 12
            ) sub
            ORDER BY time ASC
        """),
        {"device_id": str(device_id)},
    )
    rows = result.mappings().all()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Fleet summary
# ---------------------------------------------------------------------------

PeakRange = Literal["1h", "6h", "24h", "7d"]


async def _add_peaks(db: AsyncSession, devices: list[dict], span: PeakRange | None) -> None:
    """One bounded time range for all visible devices, without fetching their histories."""
    if not span or not devices:
        return
    hours = {"1h": 1, "6h": 6, "24h": 24, "7d": 168}[span]
    coverage = PEAK_COVERAGE + "," if hours > 1 else ""
    peak_sql = (
        PEAK_SQL
        if hours > 1
        else """
                SELECT max(greatest(rx,tx)::float * 8 / dt) AS peak
                FROM (
                    SELECT m.rx_bytes - lag(m.rx_bytes) OVER w AS rx,
                           m.tx_bytes - lag(m.tx_bytes) OVER w AS tx,
                           extract(epoch FROM m.time - lag(m.time) OVER w) AS dt
                    FROM interface_metrics m
                    WHERE m.device_id=d.id AND m.tenant_id=d.tenant_id
                      AND m.time >= now() - CAST(:duration AS interval) AND m.time < now()
                    WINDOW w AS (PARTITION BY m.interface ORDER BY m.time)
                ) counters WHERE dt>0 AND rx>=0
    """
    )
    rows = await db.execute(
        text(f"""
        WITH {coverage} targets AS (
            SELECT id, tenant_id, device_type, proxmox_id, proxmox_source_id
            FROM devices WHERE id = ANY(CAST(:ids AS uuid[]))
        ), rates AS (
            SELECT d.id AS device_id, r.peak
            FROM targets d CROSS JOIN LATERAL (
                {peak_sql}
            ) r WHERE r.peak IS NOT NULL
            UNION ALL
            SELECT d.id, greatest((o.payload#>>'{{sample,rx_bps}}')::float,
                                   (o.payload#>>'{{sample,tx_bps}}')::float)
            FROM targets d JOIN integration_observations o ON o.tenant_id=d.tenant_id
              AND ((o.provider='unifi' AND o.payload->>'linked_device'=CAST(d.id AS text))
                OR (o.provider='proxmox' AND d.device_type='proxmox'
                    AND o.integration_id=d.proxmox_id AND o.site_id=d.proxmox_id
                    AND o.subject=CAST(d.proxmox_source_id AS text)))
            WHERE o.observed_at >= now() - CAST(:duration AS interval) AND o.observed_at < now()
        )
        SELECT device_id, max(peak) FROM rates GROUP BY device_id
    """),
        {"ids": [d["id"] for d in devices], "duration": timedelta(hours=hours)},
    )
    peaks = {str(key): value for key, value in rows}
    for device in devices:
        device["peak_bps"] = peaks.get(str(device["id"]))


# A device without a whole position of its own stands where its site does.
_PLACED = "d.latitude IS NOT NULL AND d.longitude IS NOT NULL"
_SITE_JOIN = "LEFT JOIN sites s ON s.id=d.site_id AND s.tenant_id=d.tenant_id"

_FLEET_FIELDS = f"""
    SELECT
        {covered("d.tenant_id", "d.id")} AS in_maintenance, d.id, d.hostname, d.ip_address, d.status, d.model, d.last_seen, d.device_type, d.unifi_site_id IS NOT NULL AS unifi_linked,
        d.uptime_seconds, d.last_cpu_load, d.last_memory_used_pct,
        CASE WHEN {_PLACED} THEN d.latitude ELSE s.latitude END AS latitude,
        CASE WHEN {_PLACED} THEN d.longitude ELSE s.longitude END AS longitude,
        s.name AS site_name,
        COALESCE(p.device_id,d.upstream_id) AS upstream_id,
        CASE WHEN p.device_id IS NOT NULL THEN 'WireGuard route'
             WHEN d.upstream_id IS NOT NULL AND d.device_type='proxmox' THEN 'Host'
             WHEN d.upstream_id IS NOT NULL THEN 'Upstream' END AS relationship,
        d.tenant_id, t.name AS tenant_name
"""
_FLEET_JOINS = f"""
    FROM devices d
    JOIN tenants t ON d.tenant_id = t.id
    {_SITE_JOIN}
    LEFT JOIN vpn_targets vt ON vt.tenant_id=d.tenant_id AND vt.device_id=d.id
    LEFT JOIN vpn_peers p ON p.id=vt.peer_id AND p.tenant_id=d.tenant_id AND p.is_enabled
"""
_FLEET_SUMMARY_SQL = (
    _FLEET_FIELDS
    + """
        , wl.client_count, wl.avg_signal, cpe.cpe_signal, cpe.ap_hostname
"""
    + _FLEET_JOINS
    + """
    LEFT JOIN LATERAL (
        SELECT count(*)::int AS client_count,
               avg(signal_strength)::int AS avg_signal
        FROM wireless_links
        WHERE ap_device_id = d.id AND state IN ('active', 'discovered')
    ) wl ON true
    LEFT JOIN LATERAL (
        SELECT wl2.signal_strength AS cpe_signal,
               ap.hostname AS ap_hostname
        FROM wireless_links wl2
        JOIN devices ap ON ap.id = wl2.ap_device_id
        WHERE wl2.cpe_device_id = d.id AND wl2.state IN ('active', 'discovered')
        LIMIT 1
    ) cpe ON true
"""
)

_INVENTORY_SQL = """
    SELECT d.id, d.hostname, d.ip_address, d.status, d.model, d.device_type,
           d.unifi_site_id IS NOT NULL AS unifi_linked, d.tenant_id, t.name AS tenant_name
    FROM devices d JOIN tenants t ON t.id=d.tenant_id
"""


async def _fleet_rows(db, tenant_id, query):
    """Maintenance and VPN policies need an actual organization, even for admins."""
    if tenant_id or query == _INVENTORY_SQL:
        if tenant_id:
            query += " WHERE d.tenant_id=:tenant"
        rows = await db.execute(text(query + " ORDER BY d.hostname"), {"tenant": tenant_id})
        devices = [dict(row) for row in rows.mappings()]
        if tenant_id:
            await add_uplinks(db, tenant_id, devices)
        return devices

    # Unscoped callers already require super_admin. Skip empty organizations.
    organizations = await db.scalars(text("SELECT DISTINCT tenant_id FROM devices"))
    devices = []
    for org in organizations:
        await set_tenant_context(db, str(org))
        devices.extend(await _fleet_rows(db, org, query))
    await set_tenant_context(db, "super_admin")
    devices.sort(key=lambda d: d["hostname"])
    return devices


async def _summary(db, tenant_id, peak_range, query=_FLEET_SUMMARY_SQL):
    devices = await _fleet_rows(db, tenant_id, query)
    if tenant_id:
        await _add_peaks(db, devices, peak_range)
    elif peak_range and devices:
        # Both unscoped callers require a super admin. Metric rows still
        # require an exact tenant. On error get_db rolls back the transaction.
        groups: dict[uuid.UUID, list[dict]] = {}
        for device in devices:
            groups.setdefault(device["tenant_id"], []).append(device)
        for organization, group in groups.items():
            await set_tenant_context(db, str(organization))
            await _add_peaks(db, group, peak_range)
        await set_tenant_context(db, "super_admin")
    return devices


@router.get(
    "/tenants/{tenant_id}/fleet/summary",
    summary="Fleet summary for a tenant (latest metrics per device)",
    dependencies=[require_scope("devices:read")],
)
async def fleet_summary(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    peak_range: PeakRange | None = None,
) -> list[dict[str, Any]]:
    """
    Return fleet summary for a single tenant.

    Uses recorded dependencies without initiating discovery.
    RLS filters to only devices belonging to the tenant automatically.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    return await _summary(db, tenant_id, peak_range)


@router.get(
    "/tenants/{tenant_id}/fleet/day",
    summary="The last 24 hours of every device, one character for each quarter hour",
)
async def fleet_last_day(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _check_tenant_access(current_user, tenant_id, db)
    try:
        async with asyncio.timeout(10):
            return await fleet_day(db, tenant_id)
    except TimeoutError as exc:
        raise HTTPException(504, "The last 24 hours timed out") from exc


async def _fleet_scope(current_user, tenant_id, db):
    if tenant_id:
        await _check_tenant_access(current_user, tenant_id, db)
    elif not current_user.is_super_admin:
        raise HTTPException(403, "Select an organization")


_MAP_STATUS = text(f"""
    SELECT count(*) AS mapped,
           json_object_agg(id, json_build_object('status', status, 'maintenance', maintenance))
              FILTER (WHERE status <> 'online' OR maintenance) AS exceptions
    FROM (
        SELECT d.id, d.status, {covered("d.tenant_id", "d.id")} AS maintenance
        FROM devices d {_SITE_JOIN}
        WHERE d.tenant_id=:tenant
        AND (({_PLACED}) OR (s.latitude IS NOT NULL AND s.longitude IS NOT NULL))
    ) mapped_devices
""")


@router.get("/fleet/map-status")
async def map_status(
    tenant_id: uuid.UUID | None = None,
    current_user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    """Only mapped devices outside normal operation. Maintenance requires exact RLS scope."""
    await _fleet_scope(current_user, tenant_id, db)
    mapped = 0
    exceptions = {}
    try:
        async with asyncio.timeout(5):
            organizations = (
                [tenant_id]
                if tenant_id
                else await db.scalars(
                    text(
                        f"SELECT DISTINCT tenant_id FROM devices d WHERE site_id IS NOT NULL OR ({_PLACED})"
                    )
                )
            )
            for org in organizations:
                if not tenant_id:
                    await set_tenant_context(db, str(org))
                count, changes = (await db.execute(_MAP_STATUS, {"tenant": org})).one()
                mapped += count
                if changes:
                    exceptions.update(changes)
            if not tenant_id:
                await set_tenant_context(db, "super_admin")
    except TimeoutError as exc:
        raise HTTPException(504, "Map status timed out") from exc
    return {"mapped": mapped, "exceptions": exceptions}


@router.get("/fleet/inventory")
async def fleet_inventory(
    tenant_id: uuid.UUID | None = None,
    peak_range: PeakRange | None = None,
    current_user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    """Device choices for Traffic and Config Editor without full dashboard joins."""
    await _fleet_scope(current_user, tenant_id, db)
    if not peak_range:
        return await _summary(db, tenant_id, None, _INVENTORY_SQL)
    # Leave time for a useful response before a proxy timeout on cold storage.
    try:
        async with asyncio.timeout(15):
            return await _summary(db, tenant_id, peak_range, _INVENTORY_SQL)
    except TimeoutError as exc:
        raise HTTPException(504, "Peak ranking timed out. Sort by device name.") from exc


@router.post("/fleet/workspace")
async def fleet_workspace(
    options: Workspace,
    tenant_id: uuid.UUID | None = None,
    current_user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    """Page the operator views without wireless fan-out or active discovery."""
    await _fleet_scope(current_user, tenant_id, db)
    devices = await _fleet_rows(db, tenant_id, _FLEET_FIELDS + _FLEET_JOINS)
    result = workspace(devices, options)
    if options.mode == "overview" and tenant_id:
        result["attention"] = await attention(db, tenant_id, devices)
    return result


async def add_uplinks(db, tenant_id, devices):
    if any(d["device_type"] == "snmp" for d in devices):
        # One bounded read for the organization. Only use links from the most
        # recent complete inventory, never older samples of removed devices.
        observations = await db.execute(
            text("""WITH latest AS (
                SELECT integration_id,site_id,max(observed_at) AS observed_at
                FROM integration_observations
                WHERE tenant_id=:tenant AND provider='unifi' AND subject='inventory'
                    AND observed_at >= now()-interval '15 minutes'
                GROUP BY integration_id,site_id)
                SELECT o.integration_id,o.site_id,o.subject,o.payload->>'linked_device' AS device,
                       o.payload->>'parent' AS parent
                FROM latest JOIN integration_observations o USING(integration_id,site_id,observed_at)
                WHERE o.tenant_id=:tenant AND o.provider='unifi' AND o.payload ? 'linked_device'"""),
            {"tenant": tenant_id},
        )
        attach_uplinks(devices, observations.mappings().all())


def attach_uplinks(devices, observations):
    by_id = {str(d["id"]): d for d in devices if d["device_type"] == "snmp"}
    mapped = {
        (r["integration_id"], r["site_id"], r["subject"]): by_id[r["device"]]
        for r in observations
        if r["device"] in by_id
    }
    for r in observations:
        d = by_id.get(r["device"])
        if not d:
            continue
        d["unifi_linked"] = True
        parent = mapped.get((r["integration_id"], r["site_id"], r["parent"]))
        if parent and parent is not d and "upstream_id" in d and not d["upstream_id"]:
            d.update(upstream_id=parent["id"], relationship="UniFi uplink")


@router.get(
    "/fleet/summary",
    summary="Cross-tenant fleet summary (super_admin only)",
)
async def fleet_summary_all(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    peak_range: PeakRange | None = None,
) -> list[dict[str, Any]]:
    """
    Return fleet summary across ALL tenants.

    Only super admins can combine the organization-specific summaries.
    """
    if current_user.role != "super_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Super admin required",
        )

    return await _summary(db, None, peak_range)


# ---------------------------------------------------------------------------
# Wireless issues (dashboard)
# ---------------------------------------------------------------------------


def _wireless_issues(rows, *, include_tenant: bool) -> list[dict[str, Any]]:
    issues = []
    for row in rows:
        if row.avg_signal is not None and row.avg_signal < -70:
            issue = f"Signal: {row.avg_signal} dBm"
        elif row.ccq is not None and row.ccq < 60:
            issue = f"CCQ: {row.ccq}%"
        elif row.client_count == 0:
            issue = "No clients (was active)"
        else:
            issue = "Degraded"

        issues.append(
            {
                "device_id": str(row.device_id),
                "hostname": row.hostname,
                **({"tenant_name": row.tenant_name} if include_tenant else {}),
                "interface": row.interface,
                "issue": issue,
                "signal": row.avg_signal,
                "ccq": row.ccq,
                "client_count": row.client_count,
                "frequency": row.frequency,
            }
        )

    return issues


@router.get(
    "/tenants/{tenant_id}/fleet/wireless-issues", dependencies=[require_scope("devices:read")]
)
async def get_wireless_issues(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get wireless APs with degraded performance for a tenant."""
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        text("""
            WITH latest_wireless AS (
                SELECT DISTINCT ON (device_id, interface)
                    device_id, interface, client_count, avg_signal, ccq, frequency, time
                FROM wireless_metrics
                WHERE tenant_id = :tenant_id
                  AND time > NOW() - INTERVAL '1 hour'
                ORDER BY device_id, interface, time DESC
            )
            SELECT
                lw.device_id,
                d.hostname,
                lw.interface,
                lw.avg_signal,
                lw.ccq,
                lw.client_count,
                lw.frequency
            FROM latest_wireless lw
            JOIN devices d ON d.id = lw.device_id
            WHERE lw.avg_signal < -70
               OR lw.ccq < 60
               OR (lw.client_count = 0 AND EXISTS (
                   SELECT 1 FROM wireless_metrics wm
                   WHERE wm.device_id = lw.device_id
                     AND wm.interface = lw.interface
                     AND wm.client_count > 0
                     AND wm.time > NOW() - INTERVAL '24 hours'
                     AND wm.tenant_id = :tenant_id
               ))
            ORDER BY
                CASE WHEN d.status = 'offline' THEN 0 ELSE 1 END,
                lw.avg_signal ASC,
                lw.ccq ASC
            LIMIT 10
        """),
        {"tenant_id": str(tenant_id)},
    )

    return _wireless_issues(result.fetchall(), include_tenant=False)


@router.get("/fleet/wireless-issues")
async def get_fleet_wireless_issues(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_admin_db),  # wireless_metrics has UUID-only RLS
):
    """Get wireless APs with issues across all tenants (super_admin only)."""
    if current_user.role != "super_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Super admin required",
        )

    result = await db.execute(
        text("""
            WITH latest_wireless AS (
                SELECT DISTINCT ON (device_id, interface)
                    device_id, tenant_id, interface, client_count, avg_signal, ccq, frequency, time
                FROM wireless_metrics
                WHERE time > NOW() - INTERVAL '1 hour'
                ORDER BY device_id, interface, time DESC
            )
            SELECT
                lw.device_id,
                d.hostname,
                t.name as tenant_name,
                lw.interface,
                lw.avg_signal,
                lw.ccq,
                lw.client_count,
                lw.frequency
            FROM latest_wireless lw
            JOIN devices d ON d.id = lw.device_id AND d.tenant_id = lw.tenant_id
            JOIN tenants t ON t.id = lw.tenant_id
            WHERE lw.avg_signal < -70
               OR lw.ccq < 60
               OR (lw.client_count = 0 AND EXISTS (
                   SELECT 1 FROM wireless_metrics wm
                   WHERE wm.device_id = lw.device_id
                     AND wm.tenant_id = lw.tenant_id
                     AND wm.interface = lw.interface
                     AND wm.client_count > 0
                     AND wm.time > NOW() - INTERVAL '24 hours'
               ))
            ORDER BY
                CASE WHEN d.status = 'offline' THEN 0 ELSE 1 END,
                lw.avg_signal ASC,
                lw.ccq ASC
            LIMIT 10
        """),
    )

    return _wireless_issues(result.fetchall(), include_tenant=True)


@router.get("/tenants/{tenant_id}/fleet/wireless-counts")
async def wireless_counts(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.integrations.managed_sites import configured
    from app.integrations.unifi import IntegrationError

    if current_user.is_api_key:
        raise HTTPException(403, "Interactive login required")
    await _check_tenant_access(current_user, tenant_id, db)
    await set_tenant_context(db, str(tenant_id))
    try:
        sources = await configured(tenant_id)
    except IntegrationError as exc:
        raise HTTPException(503, str(exc)) from None
    sites = []
    linked = []
    for b in sources:
        if not b.monitor:
            continue
        linked.extend(b.snmp_links.values())
        row = (
            await db.execute(
                text(
                    """SELECT observed_at,payload FROM integration_observations WHERE tenant_id=:tenant AND provider='unifi' AND integration_id=:binding AND site_id=:site AND subject='clients' AND observed_at>now()-interval '11 minutes' ORDER BY observed_at DESC LIMIT 1"""
                ),
                dict(tenant=tenant_id, binding=b.id, site=b.site_id),
            )
        ).first()
        if not row or "counts" not in row.payload:
            sites.append(dict(label=b.label, unavailable=True))
            continue
        counts = row.payload
        names = dict(
            (
                await db.execute(
                    text(
                        """SELECT subject,payload->>'name' FROM integration_observations WHERE tenant_id=:tenant AND provider='unifi' AND integration_id=:binding AND site_id=:site AND observed_at=:at AND payload ? 'identity'"""
                    ),
                    dict(tenant=tenant_id, binding=b.id, site=b.site_id, at=row.observed_at),
                )
            ).all()
        )
        sites.append(
            dict(
                label=b.label,
                at=row.observed_at,
                total=counts["total"],
                wired=counts["wired"],
                wireless=counts["wireless"],
                aps=[
                    dict(name=names.get(k, "Unassigned"), count=v)
                    for k, v in counts["counts"].items()
                ],
            )
        )
    native = (
        await db.execute(
            text("""SELECT sum(client_count) AS clients,min(avg_signal) AS signal FROM (
    SELECT DISTINCT ON(device_id,interface) client_count,avg_signal FROM wireless_metrics
    WHERE tenant_id=:tenant AND time>now()-interval '1 hour' AND NOT(device_id=ANY(CAST(:linked AS uuid[])))
    ORDER BY device_id,interface,time DESC) latest"""),
            dict(tenant=tenant_id, linked=linked),
        )
    ).first()
    return dict(sites=sites, native=native.clients, signal=native.signal)
