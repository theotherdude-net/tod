"""Tenant-scoped facts for alert triage. Use event time, never today's inventory state."""

from sqlalchemy import text

# Device offline and agent reachability are separate alert families. A recovery
# notification has zero duration and must never become another incident.
_REMOTE = """metric ~ '^agent:[0-9a-f-]{36}:snmp:[0-9a-f-]{36}$'
             AND split_part(metric, ':', 4)=device_id::text"""

CONTEXT = text(f"""
WITH anchor AS (
    SELECT tenant_id,device_id,id,fired_at,metric,
           CASE WHEN {_REMOTE} THEN 'remote_snmp' ELSE 'offline' END AS kind,
           least(now(),fired_at+interval '1 second') AS cutoff
    FROM alert_events
    WHERE tenant_id=:tenant AND id=:alert AND device_id IS NOT NULL
      AND fired_at BETWEEN now()-interval '30 days' AND now()
      AND (resolved_at IS NULL OR resolved_at>fired_at)
      AND (metric='offline' OR ({_REMOTE}))
)
SELECT a.id,a.device_id,a.kind,a.fired_at,a.cutoff,
    (SELECT count(DISTINCT device_id) FROM alert_events
     WHERE tenant_id=a.tenant_id AND device_id IS NOT NULL
       AND fired_at > a.cutoff-interval '60 seconds' AND fired_at<=a.cutoff
       AND (resolved_at IS NULL OR resolved_at>fired_at)
       AND ((a.kind='offline' AND metric='offline')
         OR (a.kind='remote_snmp' AND split_part(metric,':',2)=split_part(a.metric,':',2)
             AND {_REMOTE}))) AS affected,
    (SELECT max(time) FROM health_metrics WHERE tenant_id=a.tenant_id AND device_id=a.device_id
       AND time BETWEEN a.cutoff-interval '5 minutes' AND a.cutoff) AS health_at,
    (SELECT max(time) FROM snmp_metrics WHERE tenant_id=a.tenant_id AND device_id=a.device_id
       AND metric_group='remote' AND time BETWEEN a.cutoff-interval '5 minutes' AND a.cutoff) AS remote_at,
    (SELECT max(start_at) FROM maintenance_windows WHERE tenant_id=a.tenant_id
       AND start_at<=a.fired_at AND end_at>a.fired_at AND created_at<=a.cutoff
       AND (updated_at IS NULL OR updated_at<=a.cutoff)
       AND (device_ids='[]'::jsonb OR device_ids @> jsonb_build_array(a.device_id::text))) AS maintenance_at,
    (SELECT max(started_at) FROM firmware_upgrade_jobs WHERE tenant_id=a.tenant_id AND device_id=a.device_id
       AND started_at<=a.fired_at AND (completed_at IS NULL OR completed_at>=a.fired_at)) AS firmware_at,
    (SELECT max(created_at) FROM router_config_diffs WHERE tenant_id=a.tenant_id AND device_id=a.device_id
       AND created_at BETWEEN a.fired_at-interval '5 minutes' AND a.cutoff
       AND (lines_added>0 OR lines_removed>0)) AS change_at
FROM anchor a
""")

# Apply permission, recovery and time constraints before the bounded RKS index.
_LIBRARY = text(f"""
SELECT n.id,n.created_at AS at,a.device_id,'team_resolution' AS kind,
       jsonb_build_object('incident_id',a.id,'report',n.body,'metric',
          CASE WHEN {_REMOTE} THEN 'remote_snmp' ELSE a.metric END) AS facts
FROM incident_notes n JOIN alert_events a ON a.id=n.alert_id AND a.tenant_id=n.tenant_id
WHERE n.tenant_id=:tenant AND n.resolution AND n.share_evidence
  AND n.created_at BETWEEN now()-interval '30 days'
                       AND coalesce(CAST(:before AS timestamptz),now())
  AND EXISTS (SELECT 1 FROM devices d WHERE d.id=a.device_id AND d.tenant_id=:tenant)
  AND a.resolved_at>a.fired_at AND a.resolved_at<=n.created_at
  AND (CAST(:device AS uuid) IS NULL OR a.device_id=:device)
ORDER BY n.created_at DESC,n.id LIMIT 201
""")


async def library(db, tenant, device=None, before=None):
    rows = await db.execute(_LIBRARY, dict(tenant=tenant, device=device, before=before))
    items = [dict(row) for row in rows.mappings()]
    return dict(tenant_id=tenant, items=items[:200], more=len(items) > 200)
