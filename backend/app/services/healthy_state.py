"""The last healthy half hour of a device before a given time, and its configuration then.

Healthy means no recorded problem, on positive evidence: samples arrived through the whole
window at the device's own rate, and no alert, maintenance window or recorded collection gap
touches it. It does not mean the configuration was right. Silence is never read as health.

`decide` and `newest_snapshot` are pure: plain rows and the time are passed in and no clock
is read. `last_healthy` and `config_at` fetch those rows for one device of one organization.
Every statement names the organization, and each read is bounded.
"""

from datetime import timedelta
from statistics import median

from sqlalchemy import text

WINDOW = timedelta(minutes=30)
SPAN = timedelta(days=30)  # how far back a healthy window is looked for
SLOWEST = timedelta(minutes=5)  # the slowest polling rate a device can be set to
LATE = 1.5  # a sample later than this many intervals after the one before leaves a hole
MOST_SAMPLES = 50_000  # newest first: 30 days at one a minute, about 6 days at one each 10 s
MOST_ROWS = 1000  # alerts, maintenance windows and gaps each
REASONS = ("no_status_history", "too_little_history", "gaps", "never_healthy")
# Device kinds whose collector stores a health sample on every poll. For any other kind,
# samples count only where some were in fact stored.
ALWAYS_SAMPLED = ("routeros",)


def _minus(stretches, bad, least):
    """The parts of each (start, end) stretch outside every bad (start, end), `least` or longer.

    A stretch may end at the moment a bad one starts, and start at the moment one ends.
    """
    out = []
    for start, end in stretches:
        cursor = start
        for low, high in bad:
            if high <= cursor or low >= end:
                continue
            if low - cursor >= least:
                out.append((cursor, low))
            cursor = max(cursor, high)
        if end - cursor >= least:
            out.append((cursor, end))
    return out


def decide(before, samples, alerts, maintenance, gaps, *, sampled_kind=True, since=None) -> dict:
    """The latest whole WINDOW ending at or before `before`, within SPAN, or why there is none.

    samples      times at which a health sample was stored
    alerts       fired_at, resolved_at (None while firing)
    maintenance  start_at, end_at
    gaps         started_at, ended_at (None while open): recorded loss of collection
    sampled_kind False when this kind of device stores no samples at all
    since        set when the reader stopped early: nothing before it is looked at

    Returns window {start, end} or None, reason (one of REASONS, None with a window),
    searched_from (nothing earlier was looked at) and interval_s (the device's own rate, the
    median spacing of its samples). reason "no_status_history": the kind stores no samples.
    "too_little_history": the samples do not span a window. "gaps": samples or collection
    were never whole for a window. "never_healthy": they were, and something was recorded
    against every such window.
    """
    since = max(since or before - SPAN, before - SPAN)
    times = sorted({t for t in samples if since <= t <= before})
    out = dict(window=None, reason=None, searched_from=since, interval_s=None)
    if not sampled_kind:
        return out | dict(reason="no_status_history")
    if len(times) < 2 or times[-1] - times[0] < WINDOW:
        return out | dict(reason="too_little_history")

    interval = median(b - a for a, b in zip(times, times[1:]))
    out["interval_s"] = interval.total_seconds()
    limit = LATE * min(interval, SLOWEST)
    runs, first = [], times[0]
    for a, b in zip(times, times[1:]):
        if b - a > limit:
            runs.append((first, a))
            first = b
    runs.append((first, times[-1]))

    def spans(rows, start, end):
        far = before + WINDOW
        return sorted((r[start], far if r[end] is None else r[end]) for r in rows)

    whole = _minus(runs, spans(gaps, "started_at", "ended_at"), WINDOW)
    if not whole:
        return out | dict(reason="gaps")
    problems = spans(alerts, "fired_at", "resolved_at") + spans(maintenance, "start_at", "end_at")
    clear = _minus(whole, sorted(problems), WINDOW)
    if not clear:
        return out | dict(reason="never_healthy")
    end = max(stop for _, stop in clear)
    return out | dict(window=dict(start=end - WINDOW, end=end))


def newest_snapshot(t, snapshots, kept_since) -> dict:
    """The newest of `snapshots` (id, collected_at) taken at or before `t`, with its age then.

    With none, reason says whether `t` is older than what is kept ("expired") or no snapshot
    had been taken by then ("none_before").
    """
    older = [s for s in snapshots if s["collected_at"] <= t]
    if not older:
        reason = "expired" if t < kept_since else "none_before"
        return dict(snapshot_id=None, collected_at=None, age_s=None, reason=reason)
    found = max(older, key=lambda s: s["collected_at"])
    age = (t - found["collected_at"]).total_seconds()
    return dict(snapshot_id=found["id"], collected_at=found["collected_at"], age_s=age, reason=None)


_VALUES = "coalesce(cpu_load,free_memory,total_memory,free_disk,total_disk,temperature)"
KIND = text("SELECT device_type FROM devices WHERE tenant_id=:t AND id=:d")
# A row with no value is a poll whose health read failed, which is not evidence of health.
SAMPLES = text(f"""SELECT time FROM health_metrics
    WHERE tenant_id=:t AND device_id=:d AND time>=:since AND time<=:before
      AND {_VALUES} IS NOT NULL
    ORDER BY time DESC LIMIT :most""")
EVER_SAMPLED = text(f"""SELECT 1 FROM health_metrics
    WHERE tenant_id=:t AND device_id=:d AND {_VALUES} IS NOT NULL LIMIT 1""")
# A recovery is stored as its own row that starts and ends at once. It is not a problem.
ALERTS = text("""SELECT fired_at, resolved_at FROM alert_events
    WHERE tenant_id=:t AND device_id=:d AND fired_at<=:before
      AND (resolved_at IS NULL OR (resolved_at>fired_at AND resolved_at>=:since))
    ORDER BY resolved_at DESC, fired_at DESC LIMIT :most""")
MAINTENANCE = text("""SELECT start_at, end_at FROM maintenance_windows
    WHERE tenant_id=:t AND start_at<=:before AND end_at>=:since
      AND (device_ids='[]'::jsonb OR device_ids @> jsonb_build_array(CAST(CAST(:d AS uuid) AS text)))
    ORDER BY end_at DESC, start_at DESC LIMIT :most""")
GAPS = text("""SELECT started_at, ended_at FROM ingest_gaps
    WHERE tenant_id=:t AND device_id=:d AND started_at<=:before
      AND (ended_at IS NULL OR ended_at>=:since)
    ORDER BY ended_at DESC, started_at DESC LIMIT :most""")
SNAPSHOT = text("""SELECT id, collected_at FROM router_config_snapshots
    WHERE tenant_id=:t AND device_id=:d AND collected_at<=:at
    ORDER BY collected_at DESC LIMIT 1""")


async def last_healthy(db, tenant, device, before) -> dict | None:
    """`decide` for one device, or None when the organization has no such device.

    `db` is the caller's session, already bound to the organization. Each read takes the
    rows that end latest, those still open first, up to its limit. Where a limit is reached
    nothing before the earliest end read is considered, since a row left unread could cover
    it, and searched_from says so.
    """
    p = dict(t=tenant, d=device, before=before, since=before - SPAN)
    kind = (await db.execute(KIND, p)).scalar_one_or_none()
    if kind is None:
        return None
    read = dict(p, most=MOST_SAMPLES)
    samples = [r.time for r in (await db.execute(SAMPLES, read)).all()]
    floor = samples[-1] if len(samples) == MOST_SAMPLES else p["since"]
    rows = {}
    for name, statement, end in (
        ("alerts", ALERTS, "resolved_at"),
        ("maintenance", MAINTENANCE, "end_at"),
        ("gaps", GAPS, "ended_at"),
    ):
        found = (await db.execute(statement, dict(p, most=MOST_ROWS))).mappings().all()
        rows[name] = [dict(r) for r in found]
        if len(found) == MOST_ROWS:
            floor = max(floor, found[-1][end] or before)
    sampled = kind in ALWAYS_SAMPLED or bool(samples)
    if not sampled:
        sampled = (await db.execute(EVER_SAMPLED, p)).first() is not None
    return decide(before, samples, **rows, sampled_kind=sampled, since=floor)


async def config_at(db, tenant, device, t, kept_since) -> dict:
    """`newest_snapshot` for one device. `kept_since` is the caller's time minus the retention."""
    found = (await db.execute(SNAPSHOT, dict(t=tenant, d=device, at=t))).mappings().all()
    return newest_snapshot(t, [dict(r) for r in found], kept_since)
