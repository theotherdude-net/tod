"""Link health: what one device's recent interface readings and link-down events show.

The rules are pure. Time, samples, events and medians are arguments, and equal
input in any order gives the same answer. A reading the device did not state is
None and never zero, so a missing field, a counter reset, a 32-bit wrap or a
restart leaves that interval unknown.

A row is stored for an interface only when a watched reading moved, and at least once
an hour. Every poll stores the interface's traffic counters whatever happens here, so a
poll with traffic counters and no row of ours means "as the last row". Reading puts
those polls back, and the rules see one sample per poll.
"""

import hashlib
import json
import logging
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal, without_transaction

logger = logging.getLogger(__name__)

WINDOW = timedelta(minutes=15)
MEDIAN_WINDOW = timedelta(hours=24)
# A trap and a log line received this close together for one interface are one link-down.
PAIR = timedelta(seconds=5)
ERRORS_PER_PACKETS = 10_000  # errors must exceed one in ten thousand packets (0.01%)
LOSS_PCT = 5.0
# The value at which each measure is a finding. Alert rules carry their own thresholds.
# A speed drop is ten percent or more below the median: a port that came up a step slower, or
# one member lost from a bundle of up to ten. A reported rate that moves a little is not one.
FINDING = {"flapping": 3, "errors_rising": 3, "speed_drop": 10, "packet_loss": 3}
METRICS = tuple(f"link_{kind}" for kind in FINDING)
# What an alert evaluation watches in a poll message. Packet counts move on every poll.
WATCHED = ("link_downs", "rx_errors", "tx_errors", "fcs_errors", "speed_mbps", "oper_up")
REMEMBER = 86_400  # seconds the last evaluation of a device is remembered
# A reading that moved is a reason to store a row. Packet counts and the uptime are not.
STORED = (
    "oper_up",
    "speed_mbps",
    "rx_errors",
    "tx_errors",
    "fcs_errors",
    "rx_drops",
    "tx_drops",
    "link_downs",
)
KEEP = 3_600  # seconds after which an unchanged interface gets a row anyway
# A row stands in for later polls no longer than this: past it the interface was not polled.
STALE = timedelta(seconds=2 * KEEP)
MAX_SAMPLES = 20_000
MAX_EVENTS = 1_000
LINK_DOWN_TRAP = "1.3.6.1.6.3.1.1.5.3"
LINK_DOWN_LOG = " link down"
_READINGS = (
    "uptime_s",
    "link_downs",
    "rx_errors",
    "tx_errors",
    "fcs_errors",
    "rx_packets",
    "tx_packets",
    "speed_mbps",
    "oper_up",
)


class Measure(NamedTuple):
    """One number about one interface, or about one check for packet_loss.

    flapping: link-downs seen in the window. errors_rising: the longest run of
    consecutive intervals with rising errors. speed_drop: percent below the
    median. packet_loss: runs at or above the loss limit.
    """

    kind: str
    subject: str
    value: float


def delta(a, b, uptime_a=None, uptime_b=None):
    """Growth of a counter between two readings, or None when it cannot be known."""
    if a is None or b is None or b < a:
        return None
    if uptime_a is not None and uptime_b is not None and uptime_b < uptime_a:
        return None
    return b - a


def _growth(a: Mapping, b: Mapping, columns) -> int | None:
    known = [
        d
        for c in columns
        if (d := delta(a.get(c), b.get(c), a.get("uptime_s"), b.get("uptime_s"))) is not None
    ]
    return sum(known) if known else None


def _window(samples: Iterable[Mapping], now: datetime) -> dict[str, list[Mapping]]:
    """Each interface's samples in the window, oldest first, one per moment."""
    by_interface: dict[str, list[Mapping]] = {}
    for s in samples:
        if now - WINDOW <= s["time"] <= now:
            by_interface.setdefault(s["interface"], []).append(s)
    for name, rows in by_interface.items():
        # A redelivered poll stores a sample twice.
        rows.sort(key=lambda s: (s["time"], [str(s.get(c)) for c in _READINGS]))
        by_interface[name] = list({s["time"]: s for s in rows}.values())
    return by_interface


def _total(rows: list[Mapping], columns) -> int | None:
    """Growth over the known intervals of the window. None when no interval is known."""
    known = [d for a, b in zip(rows, rows[1:]) if (d := _growth(a, b, columns)) is not None]
    return sum(known) if known else None


_EPOCH = datetime.fromtimestamp(0, UTC)
# Replace what is remembered only if nobody else has since. Otherwise the caller looks again.
_SWAP = """if (redis.call('GET', KEYS[1]) or '') == ARGV[1] then
  redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
  return 1
end
return 0"""


def kept(rows: Iterable[Mapping], at: datetime, remembered: Mapping | None):
    """The interfaces of one poll to store, what to remember next, and the rows to put back.

    Remembered: `seen`, the latest poll looked at; `newest`, the time of the newest row
    stored; and per interface the moment and a mark of the watched readings of its last
    stored row. Moments are microseconds. An interface is stored when it has no entry,
    when the mark differs, or when the entry is an hour old.

    A poll older than one already looked at is stored whole. The polls after it were
    judged without knowing it: where it differs from an older remembered row, that row
    is what those polls read, and it is named so the caller stores it again after this
    one. The entries are dropped, so the next poll is stored whole too.
    """
    moment = (at - _EPOCH) // timedelta(microseconds=1)
    marks = {
        row["interface"]: hashlib.sha256(
            json.dumps([row.get(c) for c in STORED]).encode()
        ).hexdigest()[:16]
        for row in rows
    }
    if not remembered:
        entries = {name: [moment, mark] for name, mark in marks.items()}
        return list(marks), dict(seen=moment, newest=moment, rows=entries), {}
    if moment < remembered["seen"]:
        back = {
            name: last[0]
            for name, mark in marks.items()
            if (last := remembered["rows"].get(name)) and last[1] != mark and last[0] < moment
        }
        newest = max(remembered["newest"] or moment, moment)
        return list(marks), dict(seen=remembered["seen"], newest=newest, rows={}), back
    moved, entries = [], {}
    for name, mark in marks.items():
        last = remembered["rows"].get(name)
        if last and last[1] == mark and moment - last[0] < KEEP * 1_000_000:
            entries[name] = last
        else:
            moved.append(name)
            entries[name] = [moment, mark]
    newest = moment if moved else remembered["newest"]
    return moved, dict(seen=moment, newest=newest, rows=entries), {}


def _key(tenant_id, device_id):
    return f"link:kept:{tenant_id}:{device_id}"


def _time(moment: int | None) -> datetime | None:
    return None if moment is None else _EPOCH + timedelta(microseconds=moment)


async def keep(redis, tenant_id, device_id, at: datetime, rows: list):
    """What to store for this poll: the interfaces, the newest row remembered before it, and
    for a late poll the rows to put back as (interface, time of the row) and the time of
    the latest poll looked at.

    What is remembered is replaced before the rows are stored, and only if no other worker
    replaced it meanwhile. The statement that stores the rows checks that the table really
    ends at that newest row and stores every row when it does not, so rows that were
    remembered and never committed, a flushed memory and an outage all end with a row too
    many, never one too few. Raises when the memory cannot be used; the caller stores all.
    """
    for _ in range(3):
        raw = await redis.get(_key(tenant_id, device_id))
        remembered = json.loads(raw) if raw else None
        moved, after, back = kept(rows, at, remembered)
        if await redis.eval(
            _SWAP, 1, _key(tenant_id, device_id), raw or "", json.dumps(after), 2 * KEEP
        ):
            newest = _time(remembered["newest"]) if remembered else None
            return moved, newest, {n: _time(m) for n, m in back.items()}, _time(after["seen"])
    raise RuntimeError("what is remembered kept changing")


async def forget(redis, tenant_id, device_id):
    """Drop what is remembered for a device. Its next poll is stored whole."""
    await redis.delete(_key(tenant_id, device_id))


def filled(rows: Iterable[Mapping], polls: Iterable[tuple[datetime, str]]) -> list[dict]:
    """One sample per poll from the rows that were stored.

    `polls` is each (time, interface) the device was polled for. A poll with no row of
    its own reads as the latest earlier row of that interface, with the uptime moved on
    by the time between them, so a restart since that row still shows. An interface is
    filled only for polls it was seen in, and never from a row older than two hours.
    """

    def order(row):
        return (row["time"], [str(row.get(c)) for c in _READINGS])

    by_interface: dict[str, list[Mapping]] = {}
    for row in rows:
        by_interface.setdefault(row["interface"], []).append(row)
    seen: dict[str, set[datetime]] = {}
    for time, name in polls:
        if name in by_interface:
            seen.setdefault(name, set()).add(time)
    samples = []
    for name, stored in by_interface.items():
        stored.sort(key=order)
        samples += [dict(row) for row in stored]
        own, at = {row["time"] for row in stored}, -1
        for time in sorted(seen.get(name, set()) - own):
            while at + 1 < len(stored) and stored[at + 1]["time"] < time:
                at += 1
            if at < 0 or time - stored[at]["time"] > STALE:
                continue
            last = stored[at]
            uptime = last.get("uptime_s")
            if uptime is not None:
                uptime += int((time - last["time"]).total_seconds())
            samples.append(dict(last, time=time, uptime_s=uptime))
    return samples


def link_downs(events: Iterable[Mapping], now: datetime) -> dict[str, int]:
    """Link-down events per interface name, counting a matching trap and log line once.

    Each event has `at`, `source` ("trap" or "syslog") and `interface`, a name or
    None. A trap whose interface is not known pairs with any log line beside it.
    Events with no name at all are counted under "".
    """

    def order(e):
        return (e["at"], e["interface"] or "")

    recent = [e for e in events if now - WINDOW <= e["at"] <= now]
    logs = sorted((e for e in recent if e["source"] == "syslog"), key=order)
    counts: dict[str, int] = {}
    for trap in sorted((e for e in recent if e["source"] == "trap"), key=order):
        beside = [
            log
            for log in logs
            if abs(log["at"] - trap["at"]) <= PAIR and trap["interface"] in (None, log["interface"])
        ]
        name = trap["interface"]
        if beside:
            pair = min(beside, key=lambda log: (abs(log["at"] - trap["at"]), order(log)))
            logs.remove(pair)
            name = name or pair["interface"]
        counts[name or ""] = counts.get(name or "", 0) + 1
    for log in logs:
        counts[log["interface"] or ""] = counts.get(log["interface"] or "", 0) + 1
    return counts


def measures(
    samples: Iterable[Mapping],
    events: Iterable[Mapping],
    now: datetime,
    *,
    medians: Mapping[str, float] | None = None,
    loss: Iterable[Mapping] | None = None,
) -> list[Measure]:
    """Every value that can be known for the 15 minutes before `now`, zeros included.

    `medians` is each interface's median speed over the previous 24 hours.
    `loss` is check results as `at`, `check` and `loss_pct`. Check results are
    supplied by the caller: this module reads no results table.
    """
    start = now - WINDOW
    by_interface = _window(samples, now)
    downs = link_downs(events, now)
    found = []
    for name in set(by_interface) | set(downs):
        rows = by_interface.get(name, [])
        counted, run, longest, errors_known = None, 0, 0, False
        for a, b in zip(rows, rows[1:]):
            if (d := _growth(a, b, ("link_downs",))) is not None:
                counted = (counted or 0) + d
            errors = _growth(a, b, ("rx_errors", "tx_errors"))
            if errors is None:
                errors = _growth(a, b, ("fcs_errors",))
            if errors is None:
                run = 0
                continue
            errors_known = True
            packets = _growth(a, b, ("rx_packets", "tx_packets"))
            rising = errors > 0 and (packets is None or errors * ERRORS_PER_PACKETS > packets)
            run = run + 1 if rising else 0
            longest = max(longest, run)
        # Events and the counter report the same link-downs, so take the larger, not the sum.
        if counted is not None or name in downs:
            found.append(Measure("flapping", name, max(counted or 0, downs.get(name, 0))))
        if errors_known:
            found.append(Measure("errors_rising", name, longest))
        median = (medians or {}).get(name)
        latest = rows[-1] if rows else {}
        speed = latest.get("speed_mbps")
        if speed is not None and median and latest.get("oper_up") is not False:
            drop = round((median - speed) * 100 / median, 1) if speed < median else 0
            found.append(Measure("speed_drop", name, drop))
    runs: dict[str, int] = {}
    for r in loss or ():
        if start <= r["at"] <= now and r["loss_pct"] is not None:
            runs[str(r["check"])] = runs.get(str(r["check"]), 0) + (r["loss_pct"] >= LOSS_PCT)
    found += [Measure("packet_loss", check, count) for check, count in runs.items()]
    return sorted(found, key=lambda m: (m.kind, m.subject))


def findings(samples, events, now, *, medians=None, loss=None) -> list[Measure]:
    """The measures that are worth an operator's attention at the default limits."""
    return [
        m
        for m in measures(samples, events, now, medians=medians, loss=loss)
        if m.value >= FINDING[m.kind]
    ]


def metrics(found: Iterable[Measure]) -> dict[str, float]:
    """One alert metric per kind: the worst interface. An unknown kind is absent.

    link_flapping is the number of link-downs observed, so none observed is zero.
    """
    worst: dict[str, float] = {"link_flapping": 0}
    for m in found:
        worst[f"link_{m.kind}"] = max(worst.get(f"link_{m.kind}", 0), m.value)
    return worst


def report(
    samples,
    events,
    now: datetime,
    *,
    medians: Mapping[str, float] | None = None,
    cut: Mapping[str, datetime] | None = None,
):
    """What the device page shows: one item per interface with a reading or event in the window.

    Growth numbers use the same delta rule as the findings and are None when not knowable.
    A measure that could not be worked out is absent. Packet loss is not part of this.
    `cut` is what `read` gave. The answer names the kinds of input a cap cut and says
    from when it examined: the start of the window, or later when something was cut.
    """
    by_interface = _window(samples, now)
    worked: dict[str, dict[str, float]] = {}
    for m in measures(samples, events, now, medians=medians):
        worked.setdefault(m.subject, {})[m.kind] = m.value
    items = []
    for name in sorted((set(by_interface) | set(worked)) - {""}):
        rows = by_interface.get(name, [])
        latest = rows[-1] if rows else {}
        items.append(
            {
                "interface": name,
                "at": latest.get("time"),
                "oper_up": latest.get("oper_up"),
                "speed_mbps": latest.get("speed_mbps"),
                "median_speed_mbps": (medians or {}).get(name),
                "errors": _total(rows, ("rx_errors", "tx_errors")),
                "fcs_errors": _total(rows, ("fcs_errors",)),
                "drops": _total(rows, ("rx_drops", "tx_drops")),
                "link_downs": _total(rows, ("link_downs",)),
                "measures": worked.get(name, {}),
                "findings": sorted(k for k, v in worked.get(name, {}).items() if v >= FINDING[k]),
            }
        )
    return {
        "as_of": now,
        "window_minutes": int(WINDOW.total_seconds() // 60),
        "cut": sorted(cut or ()),
        "examined_from": max((cut or {}).values(), default=now - WINDOW),
        "limits": {k: v for k, v in FINDING.items() if k != "packet_loss"},
        "items": items,
        "unnamed_link_downs": link_downs(events, now).get("", 0),
    }


_COLUMNS = """time, interface, uptime_s, oper_up, speed_mbps, link_downs,
           rx_errors, tx_errors, fcs_errors, rx_drops, tx_drops, rx_packets, tx_packets"""
_OURS = "tenant_id = CAST(:tenant AS uuid) AND device_id = CAST(:device AS uuid)"
# One statement: the rows of the window, the last row of each interface before it, and
# the polls each interface was seen in. Every poll stores traffic counters.
_SAMPLES = text(f"""
    (SELECT false AS poll, {_COLUMNS}
     FROM interface_health
     WHERE {_OURS} AND time >= :start AND time <= :now
     ORDER BY time DESC LIMIT :limit)
    UNION ALL
    (SELECT DISTINCT ON (interface) false, {_COLUMNS}
     FROM interface_health
     WHERE {_OURS} AND time >= :before AND time < :start
     ORDER BY interface, time DESC)
    UNION ALL
    (SELECT true, time, interface, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL
     FROM interface_metrics
     WHERE {_OURS} AND time >= :start AND time <= :now
     ORDER BY time DESC LIMIT :limit)
""")
# The speed an interface had for half of the previous day or more. Each row counts for
# the time until the next one, since a row is stored only when something moved.
_MEDIANS = text(f"""
    WITH stored AS (
        (SELECT interface, time, speed_mbps FROM interface_health
         WHERE {_OURS} AND time >= :start AND time < :latest AND interface = ANY(:names))
        UNION ALL
        (SELECT DISTINCT ON (interface) interface, time, speed_mbps FROM interface_health
         WHERE {_OURS} AND time >= :before AND time < :start AND interface = ANY(:names)
         ORDER BY interface, time DESC)
    ), spans AS (
        SELECT interface, speed_mbps, EXTRACT(EPOCH FROM LEAST(
                   LEAD(time, 1, :latest) OVER (PARTITION BY interface ORDER BY time),
                   time + :stale) - GREATEST(time, :start)) AS held
        FROM stored
    ), weights AS (
        SELECT interface, speed_mbps, SUM(held) AS held FROM spans
        WHERE speed_mbps IS NOT NULL AND held > 0 GROUP BY interface, speed_mbps
    ), ranked AS (
        SELECT interface, speed_mbps,
               SUM(held) OVER (PARTITION BY interface ORDER BY speed_mbps) AS below,
               SUM(held) OVER (PARTITION BY interface) AS total
        FROM weights
    )
    SELECT DISTINCT ON (interface) interface, speed_mbps FROM ranked
    WHERE below * 2 >= total ORDER BY interface, speed_mbps
""")
# A trap names its interface by number. The name comes from the trap itself or from
# the number the device's own polls linked to a name no later than the trap.
_EVENTS = text("""
    SELECT e.received_at, e.source, e.message,
           COALESCE(NULLIF(e.attributes->>'if_name', ''), f.name) AS trap_interface
    FROM telemetry_events e
    LEFT JOIN flow_interfaces f
      ON e.source = 'trap' AND f.tenant_id = e.tenant_id AND f.device_id = e.device_id
     AND f.since <= e.received_at
     AND f.if_index = CASE WHEN e.attributes->>'if_index' ~ '^[0-9]{1,18}$'
                           THEN CAST(e.attributes->>'if_index' AS bigint) END
    WHERE e.tenant_id = CAST(:tenant AS uuid) AND e.device_id = CAST(:device AS uuid)
      AND e.received_at >= :start AND e.received_at <= :now
      AND ((e.source = 'trap' AND e.attributes->>'trap_oid' = :trap)
           OR (e.source = 'syslog' AND e.message LIKE :log))
    ORDER BY e.received_at DESC LIMIT :limit
""")


def _scope(tenant_id, device_id, now):
    return dict(tenant=str(tenant_id), device=str(device_id), now=now, start=now - WINDOW)


def _newest(rows: list, cap: int, when):
    """The newest `cap` of the rows, and the time of the oldest one kept when there were more."""
    if len(rows) <= cap:
        return rows, None
    kept = sorted(rows, key=when, reverse=True)[:cap]
    return kept, when(kept[-1])


async def _read_samples(session, tenant_id, device_id, now):
    """One sample per poll of the window, from the rows stored and the polls made.

    Also the time of the oldest row or poll used when a cap cut either, else None. Each is
    asked for one past its cap, so a cut is known.
    """
    found = await session.execute(
        _SAMPLES,
        dict(
            _scope(tenant_id, device_id, now),
            before=now - WINDOW - STALE,
            limit=MAX_SAMPLES + 1,
        ),
    )
    rows = found.mappings().all()
    start = now - WINDOW

    def time(row):
        return row["time"]

    earlier = [r for r in rows if not r.get("poll") and time(r) < start]
    stored, rows_from = _newest(
        [r for r in rows if not r.get("poll") and time(r) >= start], MAX_SAMPLES, time
    )
    polls, polls_from = _newest([r for r in rows if r.get("poll")], MAX_SAMPLES, time)
    cut_from = max((t for t in (rows_from, polls_from) if t), default=None)
    return filled(earlier + stored, [(r["time"], r["interface"]) for r in polls]), cut_from


async def _read_events(session, tenant_id, device_id, now):
    found = await session.execute(
        _EVENTS,
        dict(
            _scope(tenant_id, device_id, now),
            trap=LINK_DOWN_TRAP,
            log="_%" + LINK_DOWN_LOG,
            limit=MAX_EVENTS + 1,
        ),
    )
    kept, cut_from = _newest(list(found), MAX_EVENTS, lambda event: event[0])
    return [
        dict(
            at=at,
            source=source,
            interface=name if source == "trap" else message.removesuffix(LINK_DOWN_LOG),
        )
        for at, source, message, name in kept
    ], cut_from


async def _read_medians(session, tenant_id, device_id, now, samples):
    names = sorted({s["interface"] for s in samples if s["speed_mbps"] is not None})
    if not names:
        return {}
    # The newest reading is compared with the day before it, so it stays out of the median.
    found = await session.execute(
        _MEDIANS,
        dict(
            tenant=str(tenant_id),
            device=str(device_id),
            start=now - MEDIAN_WINDOW,
            before=now - MEDIAN_WINDOW - STALE,
            stale=STALE,
            latest=max(s["time"] for s in samples),
            names=names,
        ),
    )
    return {name: median for name, median in found}


async def _reads(session, tenant_id, device_id, now):
    samples, samples_from = await _read_samples(session, tenant_id, device_id, now)
    events, events_from = await _read_events(session, tenant_id, device_id, now)
    medians = await _read_medians(session, tenant_id, device_id, now, samples)
    cut = {k: v for k, v in (("samples", samples_from), ("events", events_from)) if v}
    return samples, events, medians, cut


async def load(session, tenant_id, device_id, now: datetime):
    """Samples, link-down events and medians for one device of one organization.

    At most three bounded reads, each scoped to the organization and the device. A cap
    keeps the newest. This does not say whether one cut anything: `read` does.
    """
    return (await _reads(session, tenant_id, device_id, now))[:3]


async def read(session, tenant_id, device_id, now: datetime):
    """What `load` gives, cut to one span, and what a cap cut.

    What was cut names "samples" or "events" with the time of the oldest one read. Samples
    and events from before the latest of those times are left out, so what is returned
    covers one span, from that time to now, and nothing outside it.

    Not covered: when the stored rows themselves pass the cap, an interface whose last row
    is among those dropped has nothing to stand in for its polls and is absent.
    """
    samples, events, medians, cut = await _reads(session, tenant_id, device_id, now)
    if cut:
        since = max(cut.values())
        samples = [x for x in samples if x["time"] >= since]
        events = [e for e in events if e["at"] >= since]
    return samples, events, medians, cut


async def current(session, tenant_id, device_id, now: datetime) -> list[Measure]:
    samples, events, medians = await load(session, tenant_id, device_id, now)
    return measures(samples, events, now, medians=medians)


def _varies(samples, column) -> bool:
    """Whether any interface stated two different values of a column in the samples."""
    seen: dict[str, set] = {}
    for s in samples:
        if s[column] is not None:
            seen.setdefault(s["interface"], set()).add(s[column])
    return any(len(values) > 1 for values in seen.values())


async def alert_metrics(tenant_id, device_id, now: datetime, interfaces, redis) -> dict:
    """Alert metrics for the poll message just stored, reading only what the message calls for.

    The last evaluation is remembered. A message that repeats the watched readings of the
    one before, after an evaluation that found nothing, gives no metrics and reads nothing.
    Events are read when a link-down counter moved, when the device states no such counter,
    or while link-downs are still being counted. The median is read when a speed changed or
    a drop is still being reported. With nothing remembered, everything is read.
    """
    interfaces = [i for i in interfaces or () if isinstance(i, dict)]
    watched = {str(i.get("name")): [i.get(c) for c in WATCHED] for i in interfaces}
    digest = hashlib.sha256(json.dumps(watched, sort_keys=True, default=str).encode()).hexdigest()
    counted = any(type(i.get("link_downs")) is int for i in interfaces)
    key = f"link:seen:{tenant_id}:{device_id}"
    last = json.loads(await redis.get(key) or "null")
    quiet = bool(last) and last["digest"] == digest and not any(last["metrics"].values())
    if quiet and counted:
        return {}
    was = last["metrics"] if last else None
    cut = {}
    async with AdminAsyncSessionLocal() as session:
        await without_transaction(session)
        events = None
        if quiet:
            # No counter on this device: only a trap or a log line can show a link-down.
            events, cut["events"] = await _read_events(session, tenant_id, device_id, now)
            if not events:
                return {}
        samples, cut["samples"] = await _read_samples(session, tenant_id, device_id, now)
        if events is None:
            events = []
            if (
                was is None
                or not counted
                or was.get("link_flapping")
                or _varies(samples, "link_downs")
            ):
                events, cut["events"] = await _read_events(session, tenant_id, device_id, now)
        medians = {}
        if was is None or was.get("link_speed_drop") or _varies(samples, "speed_mbps"):
            medians = await _read_medians(session, tenant_id, device_id, now, samples)
    found = metrics(measures(samples, events, now, medians=medians))
    cut = sorted(kind for kind, since in cut.items() if since)
    if cut and not (last or {}).get("cut"):
        # Said when it starts, not on every poll. What was found is still true and is used.
        logger.warning(
            "link health of device %s examined only the newest part of the last %d minutes: "
            "more %s than are read",
            device_id,
            WINDOW.total_seconds() // 60,
            " and ".join(cut),
        )
    remembered = {"digest": digest, "metrics": found, "cut": cut}
    await redis.set(key, json.dumps(remembered), ex=REMEMBER)
    return found
