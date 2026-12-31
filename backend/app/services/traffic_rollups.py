"""Exact interface rates. Store interior deltas and join endpoints at query time."""

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal

_NEXT = text("""
    SELECT b FROM generate_series(
        greatest(time_bucket('15 minutes', now()-interval '7 days'),
                 time_bucket('15 minutes', (SELECT min(time) FROM interface_metrics))),
        now()-interval '16 minutes', interval '15 minutes') b
    WHERE NOT EXISTS (SELECT FROM traffic_windows WHERE bucket=b)
      AND EXISTS (SELECT FROM interface_metrics)
    ORDER BY b DESC LIMIT 1
""")

_BUILD = text("""
    INSERT INTO interface_rollups
    WITH samples AS (
        SELECT tenant_id, device_id, interface, time, rx_bytes, tx_bytes,
               rx_bytes-lag(rx_bytes) OVER w AS rx, tx_bytes-lag(tx_bytes) OVER w AS tx,
               extract(epoch FROM time-lag(time) OVER w) AS dt
        FROM interface_metrics WHERE time>=:b AND time<CAST(:b AS timestamptz)+interval '15 minutes'
        WINDOW w AS (PARTITION BY tenant_id,device_id,interface ORDER BY time)
    ), rates AS (
        SELECT *, CASE WHEN rx>=0 AND dt>0 THEN (rx*8/dt)::bigint END AS r,
                  CASE WHEN rx>=0 AND tx>=0 AND dt>0 THEN (tx*8/dt)::bigint END AS t
        FROM samples
    )
    SELECT :b, tenant_id, device_id, interface,
           min(time), first(rx_bytes,time), first(tx_bytes,time),
           max(time), last(rx_bytes,time), last(tx_bytes,time),
           max(greatest(rx,tx)::float*8/dt) FILTER (WHERE dt>0 AND rx>=0),
           sum(r), count(r), max(r), sum(t), count(t), max(t)
    FROM rates GROUP BY tenant_id,device_id,interface
""")


async def refresh_traffic_windows(limit: int = 4) -> int:
    """Bound backfill work. Each marker and its summaries commit together."""
    for n in range(limit):
        async with AdminAsyncSessionLocal.begin() as db:
            if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(916066, -1)")):
                return n
            if n == 0:
                await db.execute(
                    text("DELETE FROM traffic_windows WHERE bucket<now()-interval '7 days'")
                )
            b = await db.scalar(_NEXT)
            if b is None:
                return n
            if not await db.scalar(
                text(
                    "SELECT pg_try_advisory_xact_lock(916066, floor(extract(epoch FROM CAST(:b AS timestamptz))/900)::int)"
                ),
                {"b": b},
            ):
                return n
            await db.execute(text("INSERT INTO traffic_windows VALUES (:b)"), {"b": b})
            await db.execute(_BUILD, {"b": b})
    return limit


# Subtract only complete windows. Partial edges, missing windows and late data
# stay on the raw index. OFFSET 0 keeps each range inside the lateral scan.
def _coverage(start: str, end: str) -> str:
    return f"""
        bounds AS (SELECT {start} AS lo, {end} AS hi),
        missing AS (
            SELECT unnest(tstzmultirange(tstzrange(lo,hi,'[)')) - coalesce((
                SELECT range_agg(tstzrange(bucket,bucket+interval '15 minutes','[)'))
                FROM traffic_windows WHERE bucket>=lo AND bucket+interval '15 minutes'<=hi
            ), '{{}}'::tstzmultirange)) AS span FROM bounds
        ), gaps AS MATERIALIZED (
            SELECT lower(span) AS since, upper(span) AS until FROM missing
        )
    """


def _segments(target: str, interface_filter: str = "") -> str:
    return f"""
        segments AS (
            SELECT interface,t0,rx0,tx0,t1,rx1,tx1,peak,rx_sum,rx_count,rx_max,tx_sum,tx_count,tx_max
            FROM interface_rollups, bounds
            WHERE {target} AND bucket>=lo AND bucket+interval '15 minutes'<=hi {interface_filter}
            UNION ALL
            SELECT interface,time,rx_bytes,tx_bytes,time,rx_bytes,tx_bytes,NULL,NULL,0,NULL,NULL,0,NULL
            FROM gaps CROSS JOIN LATERAL (
                SELECT interface,time,rx_bytes,tx_bytes FROM interface_metrics
                WHERE {target} AND time>=since AND time<until {interface_filter}
                ORDER BY time DESC OFFSET 0
            ) raw
        ), deltas AS (
            SELECT *, rx0-lag(rx1) OVER w AS rx, tx0-lag(tx1) OVER w AS tx,
                   extract(epoch FROM t0-lag(t1) OVER w) AS dt
            FROM segments WINDOW w AS (PARTITION BY interface ORDER BY t0)
        )
    """


PEAK_COVERAGE = _coverage("now()-CAST(:duration AS interval)", "now()")
PEAK_SQL = f"""
    WITH {_segments("device_id=d.id AND tenant_id=d.tenant_id")}
    SELECT max(greatest(peak, CASE WHEN rx>=0 AND dt>0 THEN greatest(rx,tx)::float*8/dt END)) AS peak
    FROM deltas
"""


def chart_sql(interface_filter: str) -> str:
    return f"""
        WITH {_coverage("CAST(:start AS timestamptz)", "CAST(:end AS timestamptz)")},
        {_segments("device_id=:device_id AND tenant_id=:tenant_id", interface_filter)},
        rates AS (
            SELECT *, CASE WHEN rx>=0 AND dt>0 THEN (rx*8/dt)::bigint END AS r,
                      CASE WHEN rx>=0 AND tx>=0 AND dt>0 THEN (tx*8/dt)::bigint END AS t
            FROM deltas
        )
        SELECT time_bucket(:bucket,t0) AS bucket, interface,
            (sum(coalesce(rx_sum,0)+coalesce(r,0))/(sum(rx_count)+count(r)))::bigint AS avg_rx_bps,
            (sum(coalesce(tx_sum,0)+coalesce(t,0))/nullif(sum(tx_count)+count(t),0))::bigint AS avg_tx_bps,
            max(greatest(rx_max,r)) AS max_rx_bps, max(greatest(tx_max,t)) AS max_tx_bps
        FROM rates GROUP BY bucket,interface HAVING sum(rx_count)+count(r)>0
        ORDER BY interface,bucket
    """
