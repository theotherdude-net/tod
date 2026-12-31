"""What an incident page says: what happened, who is affected, what changed, what helped.

Everything here is read from records and put into words. Nothing is guessed: a device is
"behind" another only when a person or an integration set that upstream.
"""

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import text

from app.services import loss
from app.services.evidence import history
from app.services.maintenance import held
from app.services.redaction import redact

BEFORE = AFTER = timedelta(minutes=15)
# A change counts as recent this long before the start. A configuration is read once a day by
# default, so a shorter time would miss most changes.
CHANGED = timedelta(hours=24)
TOLD = timedelta(hours=2)
CHANGES = ["config_change", "firmware", "dependency_changed"]
ENTRIES, LOGS, DEVICES = 200, 1000, 200
_KINDS = {
    "cpu_load": "processor load is high",
    "memory_used_pct": "memory use is high",
    "disk_used_pct": "storage is nearly full",
    "temperature": "it is running hot",
    "link_flapping": "a link keeps dropping",
    "link_errors_rising": "errors are rising on a link",
    "link_speed_drop": "a link dropped to a lower speed",
    "signal_strength": "wireless signal is weak",
    "ccq": "wireless quality is poor",
    "client_count": "the number of wireless clients changed",
}
_SHAPES = (
    (re.compile("check:.+"), "a service check failed"),
    (re.compile("agent:[^:]+:check:.+", re.DOTALL), "a service check failed"),
    (re.compile("agent:[^:]+:snmp:.+"), "a remote poller cannot read it"),
    (re.compile("agent:[^:]+:offline"), "a remote poller stopped reporting"),
)
# What a person did to a device, in words. An action not named here is left out: the audit
# log holds it. Parameters are never shown, because a command can hold a secret.
ACTS = {
    "config_add": "changed the configuration",
    "config_set": "changed the configuration",
    "config_remove": "changed the configuration",
    "config_execute": "ran a command",
    "bulk_verified": "changed the configuration in bulk",
    "bulk_success": "ran a command in bulk",
    "device_update": "changed the device's settings in TOD",
    "firmware_upgrade": "started a firmware upgrade",
    "winbox_remote_session_create": "opened WinBox in the browser",
    "winbox_tunnel_open": "opened WinBox",
    "ssh_session_open": "opened SSH",
}


def words(metric) -> str:
    """What an alert says about its device."""
    if metric in _KINDS:
        return _KINDS[metric]
    return next(
        (said for shape, said in _SHAPES if metric and shape.fullmatch(metric)), "an alert fired"
    )


def _path_counts(affected, up):
    """Count affected devices from each upstream point, including that point."""
    counts = {}
    for start in affected:
        device = up.get(start)
        if device is None or device in counts:
            continue
        path = []
        while device is not None and device not in counts:
            counts[device] = None  # On this path, still to be counted.
            path.append(device)
            device = up.get(device)
        if device is not None and counts[device] is None:
            # All members of a loop reach the same devices, including themselves.
            loop = path[path.index(device) :]
            total = sum(d in affected for d in loop)
            for d in loop:
                counts[d] = total
        for d in reversed(path):
            if counts[d] is None:
                counts[d] = (d in affected) + counts.get(up.get(d), 0)
    return counts


def _roots(offline, up):
    counts = _path_counts(offline, up)
    return [d for d in offline if not counts.get(up.get(d))]


def _with_upstreams(involved, up):
    """Keep all involved devices first, then upstreams in first encounter order."""
    through = {}
    for device in involved:
        while (device := up.get(device)) is not None and device not in through:
            through[device] = None
    return dict.fromkeys(involved) | through


def headline(alerts, names, up) -> str:
    """One sentence for what the alerts of an incident record. Pure.

    `alerts` are (device, metric) in the order they fired, `names` the hostname of every
    device and `up` the upstream of each that has one.
    """
    name = lambda device: names.get(device) or "A removed device"  # noqa: E731
    gone = {d for d, metric in alerts if metric == "offline"}
    if not gone:
        if not alerts:
            return "No alert is recorded for this incident"
        device, metric = alerts[0]
        others = len({d for d, _ in alerts}) - 1
        more = f", and {others:,} more {'device' if others == 1 else 'devices'}" if others else ""
        return f"{name(device)}: {words(metric)}{more}"
    if len(gone) == 1:
        return f"{name(gone.pop())} went offline"
    top = _roots(gone, up)
    if len(top) == 1:
        return f"{name(top[0])} went offline, with {_count(len(gone) - 1)} behind it"
    shared = {up.get(d) for d in top}
    if len(shared) == 1 and None not in shared:
        return f"{_count(len(gone))} behind {name(shared.pop())} went offline"
    return f"{_count(len(gone))} went offline"


def said(alerts, names) -> list[dict]:
    """The alerts of an incident by what they say, in the order each was first said. Pure."""
    found = {}
    for a in alerts:
        what = "Stopped responding" if a.metric == "offline" else words(a.metric).capitalize()
        row = found.setdefault(
            what, dict(what=what, devices=[], alerts=0, first=a.first, last=a.first)
        )
        row["devices"].append(a.device_id)
        row["alerts"] += a.alerts
        row["first"], row["last"] = min(row["first"], a.first), max(row["last"], a.first)
    for row in found.values():
        only = list(dict.fromkeys(row["devices"]))
        row.update(devices=len(only), hostname=names.get(only[0]) if len(only) == 1 else None)
    return list(found.values())


def _count(n):
    return "1 device" if n == 1 else f"{n:,} devices"


_FOUND = """SELECT i.id,i.state,i.opened_at,i.closed_at,i.last_activity_at,i.title,i.signature
    FROM incidents i WHERE i.tenant_id=:t"""
_LIST = text(f"""{_FOUND}
      AND (CASE WHEN :current THEN i.state='open' ELSE i.state<>'open' END)
      AND (CAST(:device AS uuid) IS NULL OR EXISTS (SELECT FROM incident_alerts l
           JOIN alert_events a ON a.id=l.alert_id
           WHERE l.tenant_id=i.tenant_id AND l.incident_id=i.id AND a.device_id=:device))
    ORDER BY i.opened_at DESC,i.id LIMIT :limit""")
_ONE = text(f"{_FOUND} AND i.id=:id")
# One row for each device and kind of alert, so an alert that fired a hundred times is one.
_ALERTS = text("""SELECT l.incident_id,a.device_id,a.metric,min(a.fired_at) AS first,
        max(a.resolved_at) AS last,count(*) AS alerts,
        count(*) FILTER (WHERE a.resolved_at IS NULL) AS firing,
        count(*) FILTER (WHERE a.resolved_at IS NULL AND a.acknowledged_at IS NULL) AS waiting,
        min(CASE a.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END) AS worst,
        (array_agg(a.id ORDER BY a.fired_at DESC))[1] AS newest,
        (array_agg(a.id ORDER BY a.resolved_at DESC) FILTER (WHERE a.resolved_at>a.fired_at))[1]
            AS recovered
    FROM incident_alerts l JOIN alert_events a ON a.id=l.alert_id AND a.tenant_id=l.tenant_id
    WHERE l.tenant_id=:t AND l.incident_id=ANY(CAST(:ids AS uuid[]))
    GROUP BY 1,2,3 ORDER BY first,a.device_id,a.metric""")
_INVENTORY = text("""SELECT d.id,d.hostname,d.upstream_id,d.status,s.name AS site
    FROM devices d LEFT JOIN sites s ON s.id=d.site_id AND s.tenant_id=d.tenant_id
    WHERE d.tenant_id=:t""")


async def _inventory(db, tenant):
    rows = (await db.execute(_INVENTORY, dict(t=tenant))).all()
    return (
        {d.id: d for d in rows},
        {d.id: d.hostname for d in rows},
        {d.id: d.upstream_id for d in rows if d.upstream_id},
    )


def _summary(incident, alerts, known, names, up):
    devices = list(dict.fromkeys(a.device_id for a in alerts))
    firing = sum(a.firing for a in alerts)
    ended = max((a.last for a in alerts if a.last), default=None)
    return dict(
        id=incident.id,
        state=incident.state,
        title=headline([(a.device_id, a.metric) for a in alerts], names, up),
        opened_at=incident.opened_at,
        # An incident closed by a person while an alert still fires ended when they closed it.
        ended_at=None
        if incident.state == "open"
        else (incident.closed_at if firing else ended or incident.closed_at),
        severity=("critical", "warning", "info")[min((a.worst for a in alerts), default=2)],
        sites=sorted({known[d].site for d in devices if d in known and known[d].site}),
        devices=len(devices),
        alerts=sum(a.alerts for a in alerts),
        firing=firing,
        waiting=sum(a.waiting for a in alerts),
    )


# Rank before limiting so an older outage cannot disappear behind recent warnings.
_ATTENTION = text(f"""
    SELECT i.id, i.opened_at, count(*) OVER () AS total, count(*) AS firing,
           min(CASE a.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END) AS priority,
           array_agg(a.device_id ORDER BY a.fired_at,a.id) AS devices,
           array_agg(a.metric ORDER BY a.fired_at,a.id) AS metrics,
           max(a.value) FILTER (WHERE a.metric='cpu_load') AS cpu
    FROM incidents i
    JOIN incident_alerts l ON l.tenant_id=i.tenant_id AND l.incident_id=i.id
    JOIN alert_events a ON a.tenant_id=l.tenant_id AND a.id=l.alert_id
    WHERE i.tenant_id=:t AND i.state='open' AND a.resolved_at IS NULL
      AND a.status='firing' AND NOT {held("a")}
    GROUP BY i.id, i.opened_at
    ORDER BY priority, count(DISTINCT a.device_id) DESC, i.opened_at, i.id
    LIMIT 3""")

_FAILED_BACKUP = text("""
    SELECT d.id, d.hostname, d.backup_failed_at AS failed_at
    FROM devices d
    WHERE d.tenant_id=:t AND d.device_type='routeros' AND d.backup_failed_at IS NOT NULL
      AND NOT EXISTS (SELECT FROM config_backup_runs b WHERE b.tenant_id=d.tenant_id
                      AND b.device_id=d.id AND b.created_at>=d.backup_failed_at)
    ORDER BY d.backup_failed_at, d.id LIMIT 1""")


def overview_clue(pairs, names, up, cpu):
    """A starting point for investigation, never a diagnosis based on timing."""
    offline = {d for d, metric in pairs if metric == "offline"}
    if len(offline) > 1:
        roots = _roots(offline, up)
        if len(roots) == 1 and names.get(roots[0]):
            return f"Check {names[roots[0]]} and its uplink first."
    if len({d for d, _ in pairs}) == 1 and cpu is not None and 0 <= cpu <= 100:
        return f"Processor load reached {cpu:.0f}%."
    return None


async def attention(db, tenant: UUID, fleet):
    """Use the existing organization snapshot for names, sites and recorded relationships."""
    rows = (await db.execute(_ATTENTION, {"t": tenant})).all()
    backup = (await db.execute(_FAILED_BACKUP, {"t": tenant})).mappings().first()
    if not rows:
        return dict(items=[], total=0, backup=backup)
    known = {d["id"]: d for d in fleet if d["tenant_id"] == tenant}
    names = {k: d["hostname"] for k, d in known.items()}
    up = {k: d["upstream_id"] for k, d in known.items() if d["upstream_id"] in known}
    items = []
    for row in rows:
        pairs = list(zip(row.devices, row.metrics, strict=True))
        devices = set(row.devices)
        sites = {known[d]["site_name"] for d in devices if d in known}
        cpu = next((d for d, metric in pairs if metric == "cpu_load" and d in known), None)
        items.append(
            dict(
                id=row.id,
                title=headline(pairs, names, up),
                clue=overview_clue(pairs, names, up, row.cpu),
                severity=("critical", "warning", "info")[row.priority],
                opened_at=row.opened_at,
                devices=len(devices),
                firing=row.firing,
                sites=sorted(s for s in sites if s)[:3],
                traffic_device=cpu if len(devices) == 1 else None,
            )
        )
    return dict(items=items, total=rows[0].total, backup=backup)


async def listing(db, tenant: UUID, *, current: bool, device: UUID | None, limit: int):
    found = (
        await db.execute(_LIST, dict(t=tenant, current=current, device=device, limit=limit + 1))
    ).all()
    rows = await db.execute(_ALERTS, dict(t=tenant, ids=[i.id for i in found[:limit]]))
    held = {}
    for a in rows:
        held.setdefault(a.incident_id, []).append(a)
    inventory = await _inventory(db, tenant)
    return dict(
        items=[_summary(i, held.get(i.id, []), *inventory) for i in found[:limit]],
        more=len(found) > limit,
    )


def _changed(kind, facts) -> str:
    """A recorded change in words. An evidence row holds counts and areas, never the text."""
    if kind == "config_change":
        areas = [a for a in facts.get("areas") or [] if a != "other"]
        where = f" in {', '.join(areas)}" if areas else ""
        return f"Configuration changed{where}: {facts.get('added') or 0} lines added, {facts.get('removed') or 0} removed"
    if kind == "firmware":
        return f"Firmware upgrade to {facts.get('version')}: {facts.get('status')}"
    if kind == "dependency_changed":
        if facts.get("operation") == "cleared":
            return "Upstream device cleared"
        return f"Upstream device set to {facts.get('upstream') or 'a removed device'}"
    if kind == "backup":
        return "Configuration backed up"
    return facts.get("report") or ""


def _entry(at, kind, device, title, names, *, source="collected", severity=None, ref=None):
    return dict(
        at=at,
        at_source=source,
        kind=kind,
        device_id=device,
        hostname=names.get(device),
        title=title,
        severity=severity,
        source_ref=ref,
    )


_ACTED = text("""SELECT a.id,a.created_at,a.action,a.device_id,u.name
    FROM audit_logs a LEFT JOIN users u ON u.id=a.user_id
    WHERE a.tenant_id=:t AND a.device_id=ANY(CAST(:devices AS uuid[])) AND a.action=ANY(:acts)
      AND a.created_at BETWEEN :since AND :until ORDER BY a.created_at DESC,a.id LIMIT :limit""")


async def _acts(db, tenant, devices, names, since, until, limit=ENTRIES):
    rows = await db.execute(
        _ACTED,
        dict(t=tenant, devices=devices, acts=list(ACTS), since=since, until=until, limit=limit),
    )
    return [
        _entry(
            r.created_at, "operator_action", r.device_id,
            f"{r.name or 'Someone'} {ACTS[r.action]}", names, source="received", ref=str(r.id),
        )
        for r in rows
    ]  # fmt: skip


async def _changes(db, tenant, devices, names, start, until):
    """Recorded changes and what people did to the configuration, last first."""
    since = start - CHANGED
    rows = await history(
        db, tenant, limit=50, offset=0, devices=devices, kinds=CHANGES, since=since, until=until
    )
    found = [
        _entry(r["at"], r["kind"], r["device_id"], _changed(r["kind"], r["facts"]), names, ref=str(r["id"]))
        for r in rows
    ]  # fmt: skip
    looked = ("opened", "in TOD")
    acts = await _acts(db, tenant, devices, names, since, until, 50)
    found += [a for a in acts if not any(word in a["title"] for word in looked)]
    # What a router itself said about a change, made in TOD or not. Its log is read for a
    # shorter time than TOD's own records, because it can be long.
    told = await db.execute(
        _TOLD,
        dict(t=tenant, devices=devices, since=start - TOLD, until=until, by=_BY, phrases=_PHRASES),
    )
    found += [
        _entry(r.received_at, "log", r.device_id, redact(r.message), names, source="received", ref=str(r.id))
        for r in told
    ]  # fmt: skip
    return sorted(found, key=lambda e: e["at"], reverse=True)[:20]


# Verified fixes for incidents whose alerts said the same kind of thing.
_HELPED = text("""SELECT * FROM (
        SELECT DISTINCT ON (n.id) n.id,n.body,n.created_at,u.role,a.device_id,l.incident_id,
            a.device_id=ANY(CAST(:devices AS uuid[])) AS same_device,
            cardinality(ARRAY(SELECT unnest(i.signature) INTERSECT SELECT unnest(CAST(:signature AS text[]))))
                AS alike
        FROM incident_notes n
        JOIN alert_events a ON a.id=n.alert_id AND a.tenant_id=n.tenant_id
        JOIN incident_alerts l ON l.alert_id=a.id AND l.tenant_id=n.tenant_id
        JOIN incidents i ON i.id=l.incident_id AND i.tenant_id=n.tenant_id
        LEFT JOIN users u ON u.id=n.author_id
        WHERE n.tenant_id=:t AND n.resolution AND n.share_evidence AND i.id<>:id
          AND n.created_at BETWEEN CAST(:opened AS timestamptz) - interval '365 days' AND :now
          AND (i.signature && CAST(:signature AS text[]) OR a.metric=ANY(CAST(:metrics AS text[])))
        ORDER BY n.id
    ) h ORDER BY same_device DESC,alike DESC,created_at DESC,id LIMIT 5""")


async def page(db, tenant: UUID, incident_id: UUID):
    """The four answers, or None when the organization has no such incident."""
    incident = (await db.execute(_ONE, dict(t=tenant, id=incident_id))).first()
    if incident is None:
        return None
    alerts = (await db.execute(_ALERTS, dict(t=tenant, ids=[incident_id]))).all()
    known, names, up = await _inventory(db, tenant)
    summary = _summary(incident, alerts, known, names, up)
    # The device the others are reached through comes first. Ties keep first alert order.
    devices = dict.fromkeys(a.device_id for a in alerts)
    counts = _path_counts(devices, up)
    involved = sorted(devices, key=lambda d: counts.get(up.get(d), 0))
    # Include changes to the devices they are reached through.
    through = list(_with_upstreams(involved, up))[:DEVICES]
    now = datetime.now(UTC)
    helped = await db.execute(
        _HELPED,
        dict(
            t=tenant, id=incident_id, devices=involved, signature=incident.signature,
            metrics=list({a.metric for a in alerts if a.metric}), opened=incident.opened_at, now=now,
        ),
    )  # fmt: skip
    recovered = [a.recovered for a in alerts if a.recovered]
    return summary | dict(
        said=said(alerts, names),
        members=[
            dict(
                id=d,
                hostname=names.get(d),
                site=known[d].site if d in known else None,
                status=known[d].status if d in known else None,
                firing=any(a.firing for a in alerts if a.device_id == d),
            )
            for d in involved[:50]
        ],
        changes=await _changes(
            db, tenant, through, names,
            incident.opened_at, summary["ended_at"] or now,
        ),
        helped=[
            dict(
                id=h.id,
                text=h.body,
                at=h.created_at,
                role=h.role,
                hostname=names.get(h.device_id),
                same_device=h.same_device,
                incident_id=h.incident_id,
            )
            for h in helped
        ],
        # A note belongs to an alert. A verified fix needs one that recovered.
        note_alert=alerts[0].newest if alerts else None,
        fix_alert=recovered[0] if recovered else None,
    )  # fmt: skip


_FIRED = text("""SELECT a.id,a.device_id,a.metric,a.severity,a.fired_at,a.resolved_at
    FROM incident_alerts l JOIN alert_events a ON a.id=l.alert_id AND a.tenant_id=l.tenant_id
    WHERE l.tenant_id=:t AND l.incident_id=:id ORDER BY a.fired_at,a.id LIMIT :limit""")
# RouterOS writes who changed what as ordinary information: "interface ether3 changed by sam".
_VERBS = ("added", "changed", "removed", "moved", "disabled", "enabled")
_BY = rf"\m({'|'.join(_VERBS)}) by \S"
_PHRASES = [f"%{verb} by _%" for verb in _VERBS]
# A port that lost or found its link is ordinary information to RouterOS too.
_TELLS = _BY + r"|\mlink (down|up)\M"
# Skip the regex on ordinary messages. The LIKE patterns must admit every match.
# CASE keeps PostgreSQL from testing the regex first on the longer change window.
_TOLD = text("""SELECT id,received_at,device_id,message FROM telemetry_events
    WHERE tenant_id=:t AND device_id=ANY(CAST(:devices AS uuid[])) AND source='syslog'
      AND received_at BETWEEN :since AND :until
      AND CASE WHEN message LIKE '% by _%' AND message LIKE ANY(CAST(:phrases AS text[]))
               THEN message ~ :by ELSE false END
    ORDER BY received_at DESC,id LIMIT 20""")
_LOGGED = text("""SELECT id,received_at,device_id,source,severity,program,message
    FROM telemetry_events
    WHERE tenant_id=:t AND device_id=ANY(CAST(:devices AS uuid[]))
      AND received_at BETWEEN :since AND :until
      AND (source='trap' OR severity<=4
           OR ((message LIKE '% by _%' OR message LIKE '%link %') AND message ~ :by))
    ORDER BY received_at,id LIMIT :limit""")
_WINDOWS = text("""SELECT id,name,start_at,device_ids FROM maintenance_windows
    WHERE tenant_id=:t AND start_at<=:until AND end_at>=:since ORDER BY start_at,id LIMIT 50""")
_LEVEL = {0: "critical", 1: "critical", 2: "critical", 3: "warning", 4: "warning"}
_VARIES = re.compile(r"\d+")


def collapse(rows, names):
    """Runs of the same message from one device within a minute, as one entry with a count."""
    out, runs = [], {}
    for r in rows:
        key = (r.device_id, r.source, r.program, _VARIES.sub("#", r.message))
        run = runs.get(key)
        if run and r.received_at - run["until"] <= timedelta(seconds=60):
            run["count"] += 1
            run["until"] = r.received_at
            continue
        entry = _entry(
            r.received_at, "trap" if r.source == "trap" else "log", r.device_id,
            redact(f"{r.program}: {r.message}" if r.program else r.message), names,
            source="received", severity=_LEVEL.get(r.severity), ref=str(r.id),
        )  # fmt: skip
        runs[key] = dict(count=1, until=r.received_at, entry=entry)
        out.append(runs[key])
    for run in out:
        if run["count"] > 1:
            run["entry"]["title"] += f" ({run['count']:,} times)"
    return [run["entry"] for run in out]


async def timeline(db, tenant: UUID, incident_id: UUID):
    """What was recorded from 15 minutes before the start to 15 after the end, oldest first.

    Alerts, changes and actions are always kept ahead of logs. A kind that was cut short is
    named with how many are shown, and a period with counted loss is an entry of its own.
    """
    incident = (await db.execute(_ONE, dict(t=tenant, id=incident_id))).first()
    if incident is None:
        return None
    alerts = (await db.execute(_ALERTS, dict(t=tenant, ids=[incident_id]))).all()
    known, names, up = await _inventory(db, tenant)
    summary = _summary(incident, alerts, known, names, up)
    now = datetime.now(UTC)
    since = incident.opened_at - BEFORE
    until = min(now, (summary["ended_at"] or now) + AFTER)
    involved = dict.fromkeys(a.device_id for a in alerts)
    every = _with_upstreams(involved, up)
    for child, parent in up.items():
        if parent in involved:
            every[child] = None
    devices = list(every)[:DEVICES]
    cut, entries = [], []

    def add(kind, found, limit, total=None):
        if len(found) > limit:
            cut.append(dict(kind=kind, shown=limit, total=total))
        entries.extend(found[:limit])

    fired = (await db.execute(_FIRED, dict(t=tenant, id=incident_id, limit=ENTRIES + 1))).all()
    add(
        "alert",
        [
            _entry(
                a.fired_at, "alert", a.device_id,
                "Stopped responding" if a.metric == "offline" else words(a.metric).capitalize(),
                names, severity=a.severity, ref=str(a.id),
            )
            for a in fired
        ],
        ENTRIES, summary["alerts"],
    )  # fmt: skip
    entries += [
        _entry(
            a.resolved_at, "recovered", a.device_id,
            "Responding again" if a.metric == "offline" else "Cleared: " + words(a.metric),
            names, ref=str(a.id),
        )
        for a in fired[:ENTRIES] if a.resolved_at and a.resolved_at > a.fired_at
    ]  # fmt: skip
    window = dict(since=since, until=until)
    recorded = await history(
        db, tenant, limit=ENTRIES + 1, offset=0, devices=devices,
        kinds=[*CHANGES, "backup", "team_note", "team_resolution"], **window,
    )  # fmt: skip
    add(
        "config_change",
        [_entry(r["at"], r["kind"], r["device_id"], _changed(r["kind"], r["facts"]), names, ref=str(r["id"])) for r in recorded],
        ENTRIES,
    )  # fmt: skip
    add(
        "operator_action",
        await _acts(db, tenant, devices, names, since, until, ENTRIES + 1),
        ENTRIES,
    )
    for w in await db.execute(_WINDOWS, dict(t=tenant, **window)):
        planned = [UUID(d) for d in w.device_ids or []]
        for device in ([d for d in devices if d in planned] if planned else [None])[:20]:
            under_way = "Planned work under way" if w.start_at < since else "Planned work began"
            entries.append(
                _entry(max(w.start_at, since), "maintenance", device, f"{under_way}: {w.name}", names, ref=str(w.id))
            )  # fmt: skip
    for g in await loss.gaps(db, loss.within(tenant, ("syslog", "trap"), None, since, until, True)):
        if g["device_id"] is None or g["device_id"] in devices:
            n = g["dropped"]
            entries.append(
                _entry(
                    max(g["from"], since), "gap", g["device_id"],
                    f"{n:,} log events were lost" if n else "Log events may be missing", names,
                )
            )  # fmt: skip
    logged = (
        await db.execute(
            _LOGGED, dict(t=tenant, devices=devices, limit=LOGS + 1, by=_TELLS, **window)
        )
    ).all()
    lines = collapse(logged[:LOGS], names)
    add("log", lines, ENTRIES)
    if len(logged) > LOGS and len(lines) <= ENTRIES:
        cut.append(dict(kind="log", shown=len(lines), total=None))
    entries.sort(key=lambda e: (e["at"], e["kind"], e["source_ref"] or ""))
    shown = {e["device_id"] for e in entries}
    return dict(
        entries=entries,
        truncated=cut,
        since=since,
        until=until,
        devices=[dict(id=d, hostname=names[d]) for d in devices if d in shown and d in names],
        devices_left_out=len(every) - len(devices),
    )
