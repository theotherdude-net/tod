"""Read what `correlate` needs for one organization, from the tables as they are today.

`load` runs as the service role, which is not held back by row-level security, so every
statement names the organization itself. Two statements cannot: the poller's heartbeat and its
recorded outages belong to the whole installation and hold nothing about any organization.
Everything is read only, limited, and judged at the time passed in. Names, addresses and
message text are not returned.

Where each input comes from
  alerts    firing alert rows that name a device, those held by maintenance included, each
            with the end of the window that holds it (the product's own rule for "held")
  links     the caller's topology (topology_at.as_of(...)["links"]). Without one, today's
            operator dependencies as declared links: the present, not the incident's start.
  health    one sample for each device: the time and outcome of its latest poll
  checks    checks.verdict over the stored results of each enabled check that names a device
  events    link-down traps and log lines, with the interface as the port
  vantages  the poller and each agent that is not revoked. A device is listed under a vantage only when
            every failure alert on it can be traced to who observed it, so that `correlate`
            never takes one observer for the only one by default. The poller also says
            which devices it watches: every device it polls and has reached. An agent
            watches the devices it has stored an SNMP reading for since shortly before the
            trouble; each reading is a sample of that device. An agent with no such reading
            says its samples are not recorded.
"""

from collections import defaultdict
from datetime import timedelta
from uuid import UUID

from sqlalchemy import text

from app.services.checks import PER_TENANT, verdict
from app.services.correlation import failure_kind
from app.services.maintenance import IDENTITY_METRICS
from app.services.link_health import LINK_DOWN_LOG, LINK_DOWN_TRAP

POLLER = "poller"
MOST = dict(
    alerts=5000,
    devices=5000,
    checks=PER_TENANT,
    results=20_000,
    events=5000,
    agents=200,
    outages=200,
    readings=20_000,  # 200 agents, 100 devices each
)
EVENT_SPAN = timedelta(hours=24)  # link-down events older than this are not read
EVENT_LEAD = timedelta(minutes=15)  # how long before the earliest failure they are read from
# What the poller does for each profile when nothing is wrong. "inherit" follows a setting of
# the poller that the API does not know, so its interval stays unknown.
PROFILE_SECONDS = {"real-time": 10, "balanced": 20, "low-bandwidth": 300}
SILENT_AFTER = 3  # heartbeats an agent may miss, as the agent watch itself counts

UNSCOPED = ("heartbeat", "outages")
STATEMENTS = dict(
    alerts=text(f"""
        SELECT a.id, a.device_id, a.metric, a.fired_at,
               (SELECT max(w.end_at) FROM maintenance_windows w
                WHERE w.tenant_id = :tenant AND w.suppress_alerts
                  AND w.start_at <= :now AND :now < w.end_at
                  AND COALESCE(a.metric, '') NOT IN {IDENTITY_METRICS}
                  AND (w.device_ids = CAST('[]' AS jsonb)
                       OR w.device_ids @> jsonb_build_array(CAST(a.device_id AS text)))
               ) AS held_until
        FROM alert_events a
        WHERE a.tenant_id = :tenant AND a.status = 'firing' AND a.resolved_at IS NULL
          AND a.device_id IS NOT NULL AND a.fired_at <= :now
        ORDER BY a.fired_at DESC, a.id LIMIT :most"""),
    devices=text("""
        SELECT d.id, d.upstream_id, d.status, d.last_seen, d.polling_profile, d.polling_seconds,
               (d.encrypted_credentials IS NOT NULL OR d.encrypted_credentials_transit IS NOT NULL
                OR d.credential_profile_id IS NOT NULL) AS polled
        FROM devices d
        WHERE d.tenant_id = :tenant
        ORDER BY d.id LIMIT :most"""),
    checks=text("""
        SELECT c.id, c.device_id, c.from_server, c.agents, c.interval_s, c.failing_after,
               c.min_vantages
        FROM checks c
        WHERE c.tenant_id = :tenant AND c.enabled AND c.device_id IS NOT NULL
        ORDER BY c.id LIMIT :most"""),
    results=text("""
        SELECT r.check_id, r.vantage_id, r.at, r.state
        FROM checks c JOIN check_results r ON r.check_id = c.id
        WHERE c.tenant_id = :tenant AND r.tenant_id = :tenant
          AND c.enabled AND c.device_id IS NOT NULL AND r.at <= :now
          AND r.at > CAST(:now AS timestamptz)
                     - make_interval(secs => c.interval_s * (c.failing_after + 3))
        ORDER BY r.at DESC, r.check_id LIMIT :most"""),
    # A trap names its interface by number. The name comes from the trap itself or from the
    # number the device's own polls linked to a name no later than the trap.
    events=text("""
        SELECT e.id, e.device_id, e.received_at AS at, e.source, e.message,
               COALESCE(NULLIF(e.attributes->>'if_name', ''), f.name) AS trap_interface
        FROM telemetry_events e
        LEFT JOIN flow_interfaces f
          ON e.source = 'trap' AND f.tenant_id = :tenant AND f.device_id = e.device_id
         AND f.since <= e.received_at
         AND f.if_index = CASE WHEN e.attributes->>'if_index' ~ '^[0-9]{1,18}$'
                               THEN CAST(e.attributes->>'if_index' AS bigint) END
        WHERE e.tenant_id = :tenant AND e.device_id IS NOT NULL
          AND e.received_at >= :since AND e.received_at <= :now
          AND ((e.source = 'trap' AND e.attributes->>'trap_oid' = :trap)
               OR (e.source = 'syslog' AND e.message LIKE :log))
        ORDER BY e.received_at DESC, e.id LIMIT :most"""),
    agents=text("""
        SELECT g.id, g.last_seen, g.interval_seconds
        FROM remote_agents g
        WHERE g.tenant_id = :tenant AND g.revoked_at IS NULL
        ORDER BY g.id LIMIT :most"""),
    # The latest SNMP reading each agent stored for each device. "OK" means it answered.
    readings=text("""
        SELECT DISTINCT ON (o.integration_id, o.subject)
               o.integration_id AS agent_id, o.subject, o.observed_at AS at,
               o.payload ->> 'state' AS state
        FROM integration_observations o
        WHERE o.tenant_id = :tenant AND o.provider = 'agent' AND o.subject LIKE :subject
          AND o.observed_at >= :since AND o.observed_at <= :now
        ORDER BY o.integration_id, o.subject, o.observed_at DESC LIMIT :most"""),
    heartbeat=text("SELECT max(h.last_seen_at) FROM poller_heartbeats h"),
    outages=text("""
        SELECT o.started_at, o.ended_at
        FROM ingest_gaps o
        WHERE o.tenant_id IS NULL AND o.kind = 'poller_outage' AND o.started_at <= :now
          AND (o.ended_at IS NULL OR o.ended_at >= :since)
        ORDER BY o.started_at DESC LIMIT :most"""),
)


def _interval(device):
    if device["polling_profile"] == "custom":
        return device["polling_seconds"]
    return PROFILE_SECONDS.get(device["polling_profile"])


def _observers(alert, checks):
    """Who observed this failure: a set of vantage ids, or None when that cannot be told."""
    kind, parts = failure_kind(alert), (alert["metric"] or "").split(":")
    if kind == "offline":
        return {POLLER}
    if kind == "agent_unreachable":
        return {parts[1]}
    check = checks.get(":".join(parts[1:]))
    if check is None:
        return None
    places = {str(agent) for agent in check["agents"]}
    # A check run "from the server" is run by the poller.
    return places | {POLLER} if check["from_server"] else places


def assemble(
    now, *, alerts, devices, checks, results, events, agents, outages, readings, heartbeat,
    links=None, most=MOST,
) -> dict:  # fmt: skip
    """The seven inputs of `correlate` from rows already read, plus `cut`.

    `cut` names each read that reached its limit: its rows are the newest ones only, and an
    answer built on them may miss what was left out.
    """
    given = dict(alerts=alerts, devices=devices, checks=checks, results=results, events=events,
                 agents=agents, outages=outages, readings=readings)  # fmt: skip
    cut = [name for name, rows in given.items() if len(rows) >= most[name]]

    if links is None:
        links = [
            dict(id=f"dependency:{d['id']}", a_device=d["id"], b_device=d["upstream_id"],
                 b_identity=None, a_port=None, b_port=None, method="operator",
                 confidence="declared", last_confirmed=None)
            for d in devices
            if d["upstream_id"] is not None
        ]  # fmt: skip
    health = [
        dict(device_id=d["id"], at=d["last_seen"], up=d["status"] == "online",
             interval_s=_interval(d))
        for d in devices
        if d["last_seen"] is not None
    ]  # fmt: skip

    by_check = defaultdict(list)
    for r in results:
        by_check[r["check_id"]].append(r)
    judged = [
        verdict(c, by_check.get(c["id"], []), now) | dict(id=c["id"], device_id=c["device_id"])
        for c in checks
    ]

    downs = []
    for e in events:
        port = e["trap_interface"]
        if e["source"] != "trap":
            line = e["message"] or ""
            port = line.removesuffix(LINK_DOWN_LOG) if line.endswith(LINK_DOWN_LOG) else None
        if port and e["device_id"] is not None:
            downs.append(
                dict(id=e["id"], device_id=e["device_id"], port=port, kind="link_down", at=e["at"])
            )

    known = {str(a["id"]): a for a in agents}
    # An agent's stored reading is a sample of that device, and shows the agent watches it.
    here = {str(d["id"]): d["id"] for d in devices}
    sampled = defaultdict(set)
    for r in readings:
        kind, _, name = r["subject"].partition(":")
        who = str(r["agent_id"])
        if kind == "snmp" and name in here and who in known:
            sampled[who].add(here[name])
            health.append(
                dict(device_id=here[name], at=r["at"], up=r["state"] == "OK",
                     interval_s=known[who]["interval_seconds"])
            )  # fmt: skip
    named = {str(c["id"]): c for c in checks}
    seen_by, untraced = defaultdict(set), set()
    for a in alerts:
        if failure_kind(a):
            who = _observers(a, named)
            if who is None or not who <= known.keys() | {POLLER}:
                untraced.add(a["device_id"])
            else:
                seen_by[a["device_id"]] |= who
    watched = defaultdict(list)
    for device, who in seen_by.items():
        if device not in untraced:
            for vantage in who:
                watched[vantage].append(device)
    vantages = [
        dict(id=POLLER, devices=watched[POLLER], heartbeat_at=heartbeat, max_silence_s=None,
             gaps=[dict(start=o["started_at"], stop=o["ended_at"]) for o in outages],
             watches=sorted((d["id"] for d in devices if d["polled"] and d["last_seen"]),
                            key=str))
    ]  # fmt: skip
    vantages += [
        dict(id=id, devices=watched[id], heartbeat_at=a["last_seen"], gaps=[],
             max_silence_s=SILENT_AFTER * a["interval_seconds"], samples_recorded=id in sampled)
        | ({"watches": sorted(sampled[id], key=str)} if id in sampled else {})
        for id, a in known.items()
    ]  # fmt: skip
    for v in vantages:
        v["devices"] = sorted(v["devices"], key=str)
    return dict(
        alerts=[
            {k: a[k] for k in ("id", "device_id", "metric", "fired_at", "held_until")}
            for a in alerts
        ],
        links=links,
        health=health,
        checks=judged,
        events=downs,
        vantages=sorted(vantages, key=lambda v: v["id"]),
        cut=cut,
    )


async def load(db, tenant, now, links=None, most=MOST) -> dict:
    """`assemble` for one organization. `db` is a session of the service role.

    At most nine reads. With no firing alert only the first is made.
    """
    scope = dict(tenant=UUID(str(tenant)), now=now)

    async def read(name, **more):
        binds = scope | more if name not in UNSCOPED else dict(now=now) | more
        found = await db.execute(STATEMENTS[name], binds | dict(most=most[name]))
        return [dict(row) for row in found.mappings()]

    rows = dict(alerts=await read("alerts"))
    for name in ("devices", "checks", "results", "events", "agents", "outages", "readings"):
        rows[name] = []
    heartbeat = None
    failures = [a["fired_at"] for a in rows["alerts"] if failure_kind(a)]
    if rows["alerts"]:
        since = max(now - EVENT_SPAN, min(failures, default=now) - EVENT_LEAD)
        for name in ("devices", "checks", "results", "agents"):
            rows[name] = await read(name)
        rows["events"] = await read(
            "events", since=since, trap=LINK_DOWN_TRAP, log="_%" + LINK_DOWN_LOG
        )
        rows["outages"] = await read("outages", since=since)
        rows["readings"] = await read("readings", since=since, subject="snmp:%")
        heartbeat = await db.scalar(STATEMENTS["heartbeat"])
    return assemble(now, **rows, heartbeat=heartbeat, links=links, most=most)
