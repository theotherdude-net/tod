"""Group alerts into incidents.

A sweep is the only caller. Alert writers know nothing of incidents, so alerts, notifications
and maintenance behave the same whether this module works or not. Until a sweep has seen an
alert, the alert has no incident.
"""

import asyncio
import logging
import re
from datetime import timedelta

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services.maintenance import covered
from app.services.signatures import signature

logger = logging.getLogger(__name__)

RULE_VERSION = 2
QUIET = timedelta(minutes=15)
# Seconds between sweeps. An idle sweep is the one statement in _PROBE, read through indexes.
INTERVAL = 15
# How far apart devices along one path, or behind one device, can be noticed as one event.
ALONG = timedelta(minutes=10)
BESIDE = timedelta(minutes=2)
BATCH = 500

_NOW = "coalesce(CAST(:now AS timestamptz), now())"
# Resolved, or raised inside a maintenance window that still covers the device.
_QUIET = f"""(a.resolved_at IS NOT NULL OR
    (a.maintenance_end IS NOT NULL AND {covered("a.tenant_id", "a.device_id")}))"""
# Alerts no sweep has attached. Everything older than the newest attachment was seen by the
# sweep that made it, less ten minutes for a writer whose transaction was still open then.
# A row whose two times are equal is the record of a recovery and never fired. The upper
# bound excludes nothing real: with a bound on each side the planner expects the few rows
# there are and reads them through the index on alert time.
_UNATTACHED = f"""FROM alert_events a
    WHERE a.fired_at > coalesce((SELECT max(at) FROM incident_alerts), {_NOW})
                       - interval '10 minutes'
      AND a.fired_at <= {_NOW} + interval '1 day'
      AND a.resolved_at IS DISTINCT FROM a.fired_at
      AND NOT EXISTS (SELECT FROM incident_alerts l
                      WHERE l.tenant_id=a.tenant_id AND l.alert_id=a.id)"""
# Whether there is anything to do. The lock saves a second API worker the same work; what
# keeps an alert in one incident is the primary key of incident_alerts.
_PROBE = text(f"""SELECT pg_try_advisory_xact_lock(hashtext('tod.incidents.sweep')) AS mine,
    EXISTS (SELECT {_UNATTACHED}) AS alerts,
    EXISTS (SELECT FROM incidents WHERE state <> 'closed') AS live""")
_NEXT = text(f"""SELECT a.id,a.tenant_id,a.device_id,a.metric,a.fired_at,a.message,
        NOT {_QUIET} AS active,greatest(a.fired_at,a.resolved_at) AS last
    {_UNATTACHED} ORDER BY a.fired_at,a.id LIMIT :batch""")
_LIVE = text("""SELECT i.tenant_id,i.id,i.state,i.opened_at,i.last_activity_at,
        a.device_id,a.metric,a.fired_at
    FROM incidents i
    LEFT JOIN incident_alerts l ON l.tenant_id=i.tenant_id AND l.incident_id=i.id
    LEFT JOIN alert_events a ON a.id=l.alert_id
    WHERE i.state <> 'closed' AND i.tenant_id = ANY(:tenants)""")
# The upstream a person or an integration set. An address or a name never stands for one.
_UPSTREAM = text("""SELECT id,upstream_id FROM devices
    WHERE tenant_id = ANY(:tenants) AND upstream_id IS NOT NULL""")
_OPEN = text("""INSERT INTO incidents
        (tenant_id,opened_at,last_activity_at,state,title,root_device_id,rule_version)
    VALUES (:tenant,:fired_at,:last,:state,:title,
            (SELECT d.id FROM devices d WHERE d.id=:device AND d.tenant_id=:tenant),:version)
    RETURNING id""")
# The organization is the alert's own, and the incident must belong to it too.
_ATTACH = text(f"""INSERT INTO incident_alerts (tenant_id,incident_id,alert_id,role,reason,at)
    SELECT a.tenant_id,CAST(:incident AS uuid),a.id,CAST(:role AS text),CAST(:reason AS text),{_NOW}
    FROM alert_events a WHERE a.id=:alert""")
_TOUCH = text("""UPDATE incidents
    SET state=:state,last_activity_at=greatest(last_activity_at,:last)
    WHERE tenant_id=:tenant AND id=:incident""")
# Open while any of its alerts is neither resolved nor held by maintenance, recovered otherwise.
_SETTLE = text(f"""UPDATE incidents i
    SET state=s.state,last_activity_at=greatest(i.last_activity_at,s.last)
    FROM (SELECT o.id,max(greatest(a.fired_at,a.resolved_at)) AS last,
                 CASE WHEN coalesce(bool_or(NOT {_QUIET}),false) THEN 'open' ELSE 'recovered' END
                     AS state
          FROM incidents o
          LEFT JOIN incident_alerts l ON l.tenant_id=o.tenant_id AND l.incident_id=o.id
          LEFT JOIN alert_events a ON a.id=l.alert_id
          WHERE o.state <> 'closed' GROUP BY o.id) s
    WHERE i.id=s.id AND i.state <> s.state RETURNING i.id""")
# An alert held by maintenance is still firing: its incident waits for it.
_CLOSE = text(f"""UPDATE incidents i SET state='closed',closed_at={_NOW}
    WHERE i.state='recovered' AND i.last_activity_at <= {_NOW} - make_interval(secs => :quiet)
      AND NOT EXISTS (SELECT FROM incident_alerts l JOIN alert_events a ON a.id=l.alert_id
                      WHERE l.tenant_id=i.tenant_id AND l.incident_id=i.id
                        AND a.resolved_at IS NULL)""")
# What the alerts of some incidents say. A server check brings its kind.
_SAID = text("""SELECT i.id,a.metric,a.fired_at,c.kind AS check_kind
    FROM incidents i
    JOIN incident_alerts l ON l.tenant_id=i.tenant_id AND l.incident_id=i.id
    JOIN alert_events a ON a.id=l.alert_id
    LEFT JOIN checks c ON c.tenant_id=i.tenant_id
        AND c.id=CASE WHEN a.metric ~ '^check:[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' THEN CAST(substr(a.metric,7) AS uuid) END
    WHERE i.id = ANY(:incidents)""")
_SIGN = text("""UPDATE incidents SET signature=:signature
    WHERE id=:incident AND signature IS DISTINCT FROM CAST(:signature AS text[])""")
_PLAIN = {
    "offline": "device_offline",
    "link_errors_rising": "errors_rising",
    "link_flapping": "flapping",
}
_ID = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_NAMED = (
    (re.compile(f"check:{_ID}"), "check_failed"),
    (re.compile(f"agent:{_ID}:check:.+", re.DOTALL), "check_failed"),
    (re.compile(f"agent:{_ID}:snmp:{_ID}"), "remote_snmp"),
    (re.compile(f"agent:{_ID}:offline"), "vantage_lost"),
)


def signals(alerts) -> list[dict]:
    """The rows a signature is built from: one for each alert that says what happened.

    Pure. An alert has `metric`, `fired_at` and, for a server check, `check_kind`. Nothing
    of a metric but its kind reaches a row. A speed drop is left out: an alert does not
    hold the two speeds. Load and wireless alerts say nothing about the event.
    """
    rows = []
    for alert in alerts:
        metric = alert.get("metric")
        if not isinstance(metric, str):
            continue
        kind = _PLAIN.get(metric) or next(
            (kind for shape, kind in _NAMED if shape.fullmatch(metric)), None
        )
        if kind == "check_failed":
            rows.append(dict(kind=kind, at=alert["fired_at"], check_kind=alert.get("check_kind")))
        elif kind:
            rows.append(dict(kind=kind, at=alert["fired_at"]))
    return rows


async def _sign(db, changed):
    """Write the signature of each incident whose alerts or state this sweep changed."""
    said = {incident: [] for incident in changed}
    for row in (await db.execute(_SAID, dict(incidents=list(changed)))).mappings():
        said[row["id"]].append(row)
    for incident, alerts in said.items():
        await db.execute(
            _SIGN, dict(incident=incident, signature=signature(dict(signals=signals(alerts))))
        )


def assign(alert, open_incidents, links):
    """Where an alert belongs: (incident ID or None for a new incident, role, reason).

    Pure. `open_incidents` are the organization's incidents that are not closed, each with
    the (device, metric) pairs of its alerts and, in `offline`, when devices went offline.
    `links` is the upstream of each device that has one. It says what belongs together,
    never what the cause was.
    """
    pair = (alert["device_id"], alert["metric"])
    ordered = sorted(open_incidents, key=lambda i: (i["opened_at"], str(i["id"])))
    for incident in ordered:
        if (
            incident["state"] == "recovered"
            and pair in incident["alerts"]
            and alert["fired_at"] - incident["last_activity_at"] < QUIET
        ):
            return incident["id"], "related", "recurred"
    for incident in ordered:
        if incident["state"] == "open" and any(d == pair[0] for d, _ in incident["alerts"]):
            return incident["id"], "related", "same_device"
    if alert["metric"] == "offline" and links:
        found = _beside(alert, [i for i in ordered if i["state"] == "open"], links)
        if found:
            return found
    return None, "trigger", "first"


def _above(device, links):
    """The devices this one is reached through, nearest first."""
    path = []
    while (device := links.get(device)) is not None and device not in path:
        path.append(device)
    return path


def _beside(alert, open_incidents, links):
    """The incident of a device on this one's path, or behind the same device, that just went."""
    device, at = alert["device_id"], alert["fired_at"]
    mine = _above(device, links)
    for apart, role, reason, along in (
        (ALONG, "symptom", "upstream_offline", lambda other: other in mine),
        (ALONG, "related", "downstream_offline", lambda other: device in _above(other, links)),
        (
            BESIDE,
            "symptom",
            "same_upstream",
            lambda other: bool(mine) and mine[:1] == _above(other, links)[:1],
        ),
    ):
        for incident in open_incidents:
            if any(
                abs(at - gone) <= apart and along(other)
                for other, gone in incident.get("offline", {}).items()
            ):
                return incident["id"], role, reason
    return None


async def _attach(db, alert, live, links, now):
    tenant = alert["tenant_id"]
    incident, role, reason = assign(alert, live, links)
    state = "open" if alert["active"] else "recovered"
    found = next((i for i in live if i["id"] == incident), None)
    if found is None:
        title = (alert["message"] or alert["metric"] or "Alert")[:200]
        incident = await db.scalar(
            _OPEN,
            dict(tenant=tenant, fired_at=alert["fired_at"], last=alert["last"], state=state,
                 title=title, device=alert["device_id"], version=RULE_VERSION),
        )  # fmt: skip
        found = dict(id=incident, state=state, opened_at=alert["fired_at"],
                     last_activity_at=alert["last"], alerts=set(), offline={})  # fmt: skip
    else:
        state = "open" if alert["active"] else found["state"]
        last = max(found["last_activity_at"], alert["last"])
        await db.execute(_TOUCH, dict(tenant=tenant, incident=incident, state=state, last=last))
    attached = await db.execute(
        _ATTACH, dict(incident=incident, alert=alert["id"], role=role, reason=reason, now=now)
    )
    if attached.rowcount != 1:
        raise LookupError("The alert is gone")
    return found, state, max(found["last_activity_at"], alert["last"])


async def sweep(now=None) -> int:
    """Attach new alerts and move incidents between open, recovered and closed.

    Returns the number of alerts attached. `now` replaces the database clock for the quiet
    period; maintenance windows are always judged by the database clock.
    """
    attached = 0
    async with AdminAsyncSessionLocal.begin() as db:
        work = (await db.execute(_PROBE, dict(now=now))).one()
        if not work.mine or not (work.alerts or work.live):
            return 0
        # Before attaching, so that an alert firing again finds its incident recovered.
        changed = set((await db.execute(_SETTLE)).scalars())
        alerts = (await db.execute(_NEXT, dict(now=now, batch=BATCH))).mappings().all()
        live, links = {}, {}
        if alerts:
            tenants = list({a["tenant_id"] for a in alerts})
            if any(a["metric"] == "offline" for a in alerts):
                links = dict((await db.execute(_UPSTREAM, dict(tenants=tenants))).tuples().all())
            for row in await db.execute(_LIVE, dict(tenants=tenants)):
                incident = live.setdefault(row.tenant_id, {}).setdefault(
                    row.id,
                    dict(id=row.id, state=row.state, opened_at=row.opened_at,
                         last_activity_at=row.last_activity_at, alerts=set(), offline={}),
                )  # fmt: skip
                if row.device_id:
                    incident["alerts"].add((row.device_id, row.metric))
                    if row.metric == "offline":
                        incident["offline"][row.device_id] = row.fired_at
        for alert in alerts:
            known = live.setdefault(alert["tenant_id"], {})
            try:
                # One alert that cannot be placed must not keep the others from their incidents.
                async with db.begin_nested():
                    found, state, last = await _attach(db, alert, list(known.values()), links, now)
            except Exception as error:
                logger.warning(
                    "Alert %s was not attached to an incident (%s)",
                    alert["id"],
                    type(error).__name__,
                )
                continue
            found.update(state=state, last_activity_at=last)
            found["alerts"].add((alert["device_id"], alert["metric"]))
            if alert["metric"] == "offline":
                found["offline"][alert["device_id"]] = alert["fired_at"]
            known[found["id"]] = found
            changed.add(found["id"])
            attached += 1
        if changed:
            try:
                # A signature that cannot be written must not undo what was attached.
                async with db.begin_nested():
                    await _sign(db, changed)
            except Exception as error:
                logger.warning("Incident signatures were not written (%s)", type(error).__name__)
        await db.execute(_CLOSE, dict(now=now, quiet=QUIET.total_seconds()))
    return attached


async def _run():
    while True:
        try:
            await sweep()
        except Exception as error:
            logger.warning("Incident sweep failed (%s)", type(error).__name__)
        await asyncio.sleep(INTERVAL)


def start():
    return asyncio.create_task(_run())
