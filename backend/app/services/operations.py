"""Tenant-scoped operating signals. No credentials, command text or backup contents."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy import text
from app.services.maintenance import held

from app.services.backup_scheduler import DEFAULT_CRON, _cron_to_trigger


@lru_cache(maxsize=512)
def next_run(expression, since):
    trigger = _cron_to_trigger(expression) or _cron_to_trigger(DEFAULT_CRON)
    return trigger.get_next_fire_time(None, since + timedelta(seconds=1))


def backup_state(row, now):
    if row["device_type"] != "routeros":
        return "Not applicable"
    last = row["backup_at"]
    if row.get("verification_failed"):
        return "Verification failed"
    if row["backup_failed_at"] and (not last or row["backup_failed_at"] > last):
        return "Failed"
    if not row["enabled"]:
        return "Disabled"
    if not last:
        return "Never backed up"
    due = next_run(row["cron"] or DEFAULT_CRON, max(last, row["schedule_start"]))
    if due and now > due + timedelta(minutes=15):
        return "Overdue"
    return "Current"


def coverage(row, cutoff):
    if row["gap"]:
        return "Delivery gap"
    if not row["last_seen"]:
        return "Never seen"
    if row["last_seen"] < cutoff:
        return "Poll interrupted"
    if not row["sample_at"]:
        return "No samples in 24h"
    if row["sample_at"] < cutoff:
        return "Stale metrics"
    return "Current"


def drift(row):
    if row["device_type"] != "routeros":
        return "Not applicable"
    if not row["snapshot_id"]:
        return "No snapshot"
    if not row["approved_config_hash"]:
        return "No baseline"
    return "Matches" if row["approved_config_hash"] == row["sha256_hash"] else "Changed"


def group_incidents(rows):
    """Only follow confirmed parent links through simultaneous offline alerts."""
    outages = {r["id"]: r for r in rows if r["offline_at"]}
    groups = {}
    roots = {}
    for device_id in outages:
        path = []
        current = device_id
        seen = set()
        while current in outages and current not in roots and current not in seen:
            seen.add(current)
            path.append(current)
            current = outages[current]["upstream_id"]
        for member in reversed(path):
            parent = outages[member]["upstream_id"]
            root = roots.get(parent, member)
            if abs(outages[root]["offline_at"] - outages[member]["offline_at"]) > timedelta(
                minutes=5
            ):
                root = member
            roots[member] = root
            groups.setdefault(root, []).append(member)
    return [{"root": root, "members": members} for root, members in groups.items()]


FLEET = text(f"""
SELECT d.id, d.hostname, d.status, d.device_type, d.upstream_id, d.last_seen,
 d.approved_config_hash, d.config_approved_at, d.backup_failed_at, d.site_id,
 b.created_at AS backup_at, b.commit_sha, b.encryption_tier,
 CASE WHEN b.commit_sha=d.verified_backup_sha THEN d.backup_verified_at END AS verified_at,
 coalesce(b.commit_sha=d.verified_backup_sha AND d.backup_verified_at IS NULL,false) AS verification_failed,
 coalesce(s.enabled,true) AS enabled, s.cron_expression AS cron,
 coalesce(s.created_at,d.created_at) AS schedule_start,
 c.id AS snapshot_id, c.sha256_hash, c.collected_at AS snapshot_at,
 a.offline_at, a.active,
 greatest(
 CASE WHEN d.device_type='proxmox' AND d.proxmox_seen >= now()-interval '24 hours' AND d.status<>'unknown' THEN d.proxmox_seen END,
 (SELECT max(o.observed_at) FROM integration_observations o
    WHERE o.tenant_id=d.tenant_id AND o.provider='unifi'
    AND o.payload->>'linked_device'=d.id::text
    AND o.observed_at >= now()-interval '24 hours'
    AND jsonb_strip_nulls(o.payload->'sample') ?| array['cpu_percent','memory_percent','rx_bps','tx_bps','uptime_seconds','last_heartbeat']),
 (SELECT time FROM health_metrics m WHERE m.device_id=d.id AND m.tenant_id=d.tenant_id
    AND time >= now()-interval '24 hours' ORDER BY time DESC LIMIT 1),
 (SELECT time FROM snmp_metrics m WHERE m.device_id=d.id AND m.tenant_id=d.tenant_id
    AND time >= now()-interval '24 hours' ORDER BY time DESC LIMIT 1),
 (SELECT time FROM interface_metrics m WHERE m.device_id=d.id AND m.tenant_id=d.tenant_id
    AND time >= now()-interval '24 hours' ORDER BY time DESC LIMIT 1)
 ) AS sample_at,
 EXISTS(SELECT 1 FROM ingest_gaps g WHERE g.device_id=d.id AND g.tenant_id=d.tenant_id
    AND g.ended_at IS NULL) AS gap
FROM devices d
LEFT JOIN LATERAL (SELECT created_at,commit_sha,encryption_tier FROM config_backup_runs
 WHERE tenant_id=d.tenant_id AND device_id=d.id ORDER BY created_at DESC LIMIT 1) b ON true
LEFT JOIN LATERAL (SELECT cron_expression,enabled,created_at FROM config_backup_schedules
 WHERE tenant_id=d.tenant_id AND (device_id=d.id OR device_id IS NULL)
 ORDER BY device_id NULLS LAST,created_at DESC LIMIT 1) s ON true
LEFT JOIN LATERAL (SELECT id,sha256_hash,collected_at FROM router_config_snapshots
 WHERE tenant_id=d.tenant_id AND device_id=d.id ORDER BY collected_at DESC,id DESC LIMIT 1) c ON true
LEFT JOIN (SELECT device_id, count(*) AS active,
 min(fired_at) FILTER (WHERE metric IN ('offline','device_offline')) AS offline_at
 FROM alert_events ae WHERE tenant_id=:tenant AND NOT {held("ae")} AND status='firing' AND resolved_at IS NULL
 GROUP BY device_id) a ON a.device_id=d.id
WHERE d.tenant_id=:tenant ORDER BY d.hostname,d.id
""")


async def fleet(db, tenant, minutes):
    now = datetime.now(timezone.utc)
    rows = [dict(r) for r in (await db.execute(FLEET, {"tenant": tenant})).mappings()]
    for row in rows:
        row["backup"] = backup_state(row, now)
        row["coverage"] = coverage(row, now - timedelta(minutes=minutes))
        row["drift"] = drift(row)
        row.pop("approved_config_hash")
        row.pop("sha256_hash")
        row["cron"] = row["cron"] or DEFAULT_CRON
    return {"devices": rows, "incidents": group_incidents(rows), "as_of": now}


TIMELINE = text("""
WITH history AS (
 SELECT device_id,fired_at AS at,'Alert · '||coalesce(metric,'device') AS activity
 FROM alert_events WHERE tenant_id=:tenant AND device_id=ANY(:ids) AND (resolved_at IS NULL OR fired_at < resolved_at)
 UNION ALL
 SELECT device_id,resolved_at,'Recovered · '||coalesce(metric,'device') FROM alert_events
 WHERE tenant_id=:tenant AND device_id=ANY(:ids) AND resolved_at IS NOT NULL AND fired_at < resolved_at
 UNION ALL
 SELECT device_id,created_at,'Config changed · +'||lines_added||' / −'||lines_removed
 FROM router_config_diffs WHERE tenant_id=:tenant AND device_id=ANY(:ids)
 UNION ALL
 SELECT device_id,created_at,'Backup · '||trigger_type FROM config_backup_runs
 WHERE tenant_id=:tenant AND device_id=ANY(:ids)
 UNION ALL
 SELECT device_id,coalesce(completed_at,started_at,created_at),'Firmware '||target_version||' · '||status
 FROM firmware_upgrade_jobs WHERE tenant_id=:tenant AND device_id=ANY(:ids)
 UNION ALL
 SELECT device_id,started_at,'Monitoring gap · '||kind FROM ingest_gaps
 WHERE tenant_id=:tenant AND device_id=ANY(:ids)
 UNION ALL
 SELECT id,backup_failed_at,'Backup failed' FROM devices WHERE tenant_id=:tenant AND id=ANY(:ids)
)
SELECT device_id,at,activity FROM history WHERE at >= now()-interval '30 days'
ORDER BY at DESC LIMIT 200
""")

# A change is counted when its newer snapshot was collected at or after the time. The
# table of changes has no index by device or time, so each change is reached from its older
# snapshot: those collected since the time, and the last one before it.
# MATERIALIZED: otherwise each count is worked out twice, once to filter and once to return.
ACTIVITY = text("""
WITH counted AS MATERIALIZED (
 SELECT d.id,
  (SELECT count(*) FROM router_config_snapshots s
    JOIN router_config_diffs f ON f.old_snapshot_id=s.id AND f.tenant_id=:tenant
    WHERE s.tenant_id=:tenant AND s.device_id=d.id AND s.collected_at >= coalesce(
     (SELECT max(collected_at) FROM router_config_snapshots
       WHERE tenant_id=:tenant AND device_id=d.id AND collected_at < :since), :since)) AS changes,
  (SELECT count(*) FROM config_backup_runs
    WHERE tenant_id=:tenant AND device_id=d.id AND created_at >= :since) AS backups
 FROM devices d WHERE d.tenant_id=:tenant)
SELECT id, changes, backups FROM counted
WHERE changes > 0 OR backups > 0 ORDER BY id LIMIT :limit
""")
