"""Recent operational evidence for one organization, read from the tables that record it."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

HISTORY = text("""
    WITH history AS (
        SELECT id,device_id,fired_at AS at,'alert' AS kind,
          jsonb_build_object('severity', severity, 'metric',metric) AS facts
          FROM alert_events WHERE tenant_id=:t
        UNION ALL
        SELECT id,device_id,resolved_at,'recovered',jsonb_build_object('metric',metric)
          FROM alert_events WHERE tenant_id=:t AND resolved_at IS NOT NULL
        UNION ALL
        SELECT n.id,a.device_id,n.created_at,
          CASE WHEN n.resolution THEN 'team_resolution' ELSE 'team_note' END,
          jsonb_build_object('incident_id',a.id,'report',n.body)
          FROM incident_notes n JOIN alert_events a ON a.id=n.alert_id AND a.tenant_id=n.tenant_id
          WHERE n.tenant_id=:t AND n.share_evidence AND CAST(:site AS uuid) IS NULL
        UNION ALL
        SELECT f.id,f.device_id,f.created_at,'config_change',
          jsonb_build_object('added',f.lines_added,'removed',f.lines_removed,
            'areas', ARRAY(
                SELECT DISTINCT CASE
                    WHEN c.component ~ '^(ip|ipv6)/firewall(/|$)' THEN 'firewall'
                    WHEN c.component ~ '^(ip|ipv6)/route(/|$)|^routing(/|$)' THEN 'routing'
                    WHEN c.component ~ '^interface/(wifi|wireless)(/|$)' THEN 'wireless'
                    WHEN c.component ~ '^interface/wireguard(/|$)' THEN 'wireguard'
                    WHEN c.component ~ '^interface(/|$)' THEN 'interface'
                    WHEN c.component ~ '^(ip|ipv6)/address(/|$)' THEN 'address'
                    WHEN c.component ~ '^ip/dhcp-' THEN 'dhcp'
                    WHEN c.component ~ '^ip/dns(/|$)' THEN 'dns'
                    ELSE 'other' END
                FROM router_config_changes c
                WHERE c.diff_id=f.id AND c.device_id=f.device_id AND c.tenant_id=:t
                ORDER BY 1))
          FROM router_config_diffs f WHERE f.tenant_id=:t
        UNION ALL
        SELECT id,device_id,coalesce(completed_at,started_at,created_at),'firmware',
          jsonb_build_object('version',target_version,'status',status)
          FROM firmware_upgrade_jobs WHERE tenant_id=:t
        UNION ALL
        SELECT id,device_id,created_at,'backup','{}'::jsonb
          FROM config_backup_runs WHERE tenant_id=:t
        UNION ALL
        SELECT a.id,a.device_id,a.created_at,'dependency_changed',
          jsonb_strip_nulls(jsonb_build_object(
            'operation', CASE WHEN a.resource_id IS NULL THEN 'cleared'
                              WHEN parent.id IS NULL THEN 'unavailable' ELSE 'assigned' END,
            'upstream_id', parent.id, 'upstream', parent.hostname))
          FROM audit_logs a LEFT JOIN devices parent
            ON parent.tenant_id=a.tenant_id AND parent.id::text=a.resource_id AND (CAST(:site AS uuid) IS NULL OR parent.site_id=:site)
          WHERE a.tenant_id=:t AND a.action='dependency_changed'
    )
    SELECT h.*,d.hostname FROM history h JOIN devices d ON d.id=h.device_id AND d.tenant_id=:t
    WHERE h.at>=coalesce(CAST(:since AS timestamptz),now()-interval '30 days')
      AND (CAST(:until AS timestamptz) IS NULL OR h.at<=:until)
      AND (CAST(:device AS uuid) IS NULL OR d.id=:device)
      AND (CAST(:devices AS uuid[]) IS NULL OR d.id=ANY(CAST(:devices AS uuid[])))
      AND (CAST(:kinds AS text[]) IS NULL OR h.kind=ANY(CAST(:kinds AS text[])))
      AND (CAST(:site AS uuid) IS NULL OR d.site_id=:site)
      AND (CAST(:record AS uuid) IS NULL OR h.id=:record)
    ORDER BY h.at DESC,h.kind,h.id LIMIT :limit OFFSET :offset
    """)


async def history(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    limit: int,
    offset: int,
    device_id: UUID | None = None,
    record_id: UUID | None = None,
    site: UUID | None = None,
    devices: list[UUID] | None = None,
    kinds: list[str] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return up to `limit` entries, newest first. The caller has already checked access.

    Without `since` the answer goes back 30 days.
    """
    rows = await db.execute(
        HISTORY,
        dict(
            t=tenant_id,
            site=site,
            device=device_id,
            record=record_id,
            limit=limit,
            offset=offset,
            devices=devices,
            kinds=kinds,
            since=since,
            until=until,
        ),
    )
    return [dict(row) for row in rows.mappings()]
