"""The last 24 hours of every device in one organization, one character for each quarter hour.

It reads only the traffic summaries TOD already keeps and the outages it already recorded, so
opening the Overview never scans raw readings. `0` to `9` is how busy the device was next to its
own busiest quarter hour of the day, `x` is a quarter hour in which it was not responding, and
`.` is one with no traffic reading.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text

CELLS = 96
STEP = timedelta(minutes=15)

_NEWEST = text("SELECT max(bucket) FROM traffic_windows WHERE bucket>=:since AND bucket<:end")
_BUSY = text("""
    SELECT device_id, array_agg(cell) AS cells, array_agg(peak) AS peaks
    FROM (SELECT device_id, (extract(epoch FROM bucket-:start)/900)::int AS cell, max(peak) AS peak
          FROM interface_rollups
          WHERE tenant_id=:tenant AND bucket>=:start AND bucket<:end AND peak IS NOT NULL
          GROUP BY device_id, bucket) quarters
    GROUP BY device_id
""")
_DOWN = text("""
    SELECT device_id, fired_at, resolved_at FROM alert_events
    WHERE tenant_id=:tenant AND metric='offline' AND device_id IS NOT NULL
      AND fired_at<:end AND (resolved_at IS NULL OR resolved_at>:start)
""")
_DEVICES = text("""
    SELECT d.id, d.hostname, d.status, s.name AS site_name
    FROM devices d LEFT JOIN sites s ON s.id=d.site_id AND s.tenant_id=d.tenant_id
    WHERE d.tenant_id=:tenant ORDER BY s.name NULLS LAST, d.hostname, d.id
""")


def cells(busy: dict[int, float], down: list[tuple[int, int]]) -> str:
    """One character for each quarter hour. An outage is shown over the traffic around it."""
    top = max(busy.values(), default=0)
    day = ["."] * CELLS
    for cell, peak in busy.items():
        if 0 <= cell < CELLS:
            day[cell] = str(round(9 * peak / top)) if top else "0"
    for first, last in down:
        for cell in range(max(first, 0), min(last, CELLS - 1) + 1):
            day[cell] = "x"
    return "".join(day)


def newest_end(now: datetime, summarized: datetime | None) -> datetime:
    """Where the day ends: the newest summary, or half an hour ago if summaries are behind."""
    quarter = datetime.fromtimestamp(now.timestamp() // 900 * 900, UTC)
    behind = quarter - 2 * STEP
    return max(summarized + STEP, behind) if summarized else behind


async def fleet_day(db, tenant_id, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    summarized = await db.scalar(_NEWEST, {"since": now - timedelta(days=1), "end": now})
    end = newest_end(now, summarized)
    span = {"tenant": tenant_id, "start": end - CELLS * STEP, "end": end}
    busy = {
        r.device_id: dict(zip(r.cells, r.peaks, strict=True)) for r in await db.execute(_BUSY, span)
    }
    down: dict = {}
    for device, fired, resolved in await db.execute(_DOWN, span):
        # An outage that ends on the quarter hour does not reach into the next one.
        last = ((resolved or end) - span["start"] - timedelta(microseconds=1)) // STEP
        down.setdefault(device, []).append(((fired - span["start"]) // STEP, last))
    return {
        "start": span["start"],
        "step_minutes": 15,
        "devices": [
            {
                **row,
                "peak_bps": max(busy.get(row["id"], {}).values(), default=None),
                "day": cells(busy.get(row["id"], {}), down.get(row["id"], [])),
            }
            for row in (await db.execute(_DEVICES, {"tenant": tenant_id})).mappings()
        ],
    }
