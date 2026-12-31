"""NATS JetStream subscriber for device metrics events.

Subscribes to device.metrics.> and inserts into TimescaleDB hypertables:
  - interface_metrics  — per-interface rx/tx byte counters
  - health_metrics     — CPU, memory, disk, temperature per device
  - wireless_metrics   — per-wireless-interface aggregated client stats
  - snmp_metrics       — custom SNMP OID metrics (UPS, vendor, tenant profiles)

Also maintains denormalized last_cpu_load and last_memory_used_pct columns
on the devices table for efficient fleet table display.

Uses AdminAsyncSessionLocal (superuser bypass RLS) so metrics from any tenant
can be written without setting app.current_tenant.
"""

import asyncio
import json
import logging
from collections import Counter

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services import link_health
from app.services.telemetry_consumer import process, subscribe, stop
from app.services.metric_ingestion import insert_metric_rows, parse_timestamp
from app.services.nats_subscriber import _parse_uptime

logger = logging.getLogger(__name__)


# =============================================================================
# INSERT HANDLERS
# =============================================================================


async def _insert_health_metrics(session, *events: dict) -> None:
    """Insert health readings and update devices. At most one event for each device."""

    # Parse numeric values; treat empty strings as NULL.
    def parse_int(val: str | None) -> int | None:
        if not val:
            return None
        try:
            return int(val)
        except (ValueError, TypeError):
            return None

    rows = []
    for data in events:
        health = data.get("health")
        if not health:
            logger.warning("health metrics event missing 'health' field — skipping")
            continue
        row = {
            key: parse_int(health.get(key))
            for key in (
                "cpu_load",
                "free_memory",
                "total_memory",
                "free_disk",
                "total_disk",
                "temperature",
            )
        }
        row["time"] = parse_timestamp(data.get("collected_at"))
        row["device_id"], row["tenant_id"] = data.get("device_id"), data.get("tenant_id")
        rows.append(row)
    if not rows:
        return
    await insert_metric_rows(
        session,
        """
            INSERT INTO health_metrics
                (time, device_id, tenant_id, cpu_load, free_memory, total_memory,
                 free_disk, total_disk, temperature)
            VALUES
                (:time, :device_id, :tenant_id, :cpu_load, :free_memory, :total_memory,
                 :free_disk, :total_disk, :temperature)
        """,
        rows,
    )

    # Update denormalized columns on devices for fleet table display.
    # Compute memory percentage in Python to avoid asyncpg type ambiguity.
    def used_pct(free, total):
        return (
            round((1.0 - free / total) * 100) if total and total > 0 and free is not None else None
        )

    await session.execute(
        text("""
            UPDATE devices d SET
                last_cpu_load = COALESCE(v.cpu_load, d.last_cpu_load),
                last_memory_used_pct = COALESCE(v.mem_pct, d.last_memory_used_pct),
                updated_at = NOW()
            FROM unnest(CAST(:devices AS uuid[]), CAST(:cpu_loads AS smallint[]),
                        CAST(:mem_pcts AS smallint[])) AS v(id, cpu_load, mem_pct)
            WHERE d.id = v.id
        """),
        {
            "devices": [r["device_id"] for r in rows],
            "cpu_loads": [r["cpu_load"] for r in rows],
            "mem_pcts": [used_pct(r["free_memory"], r["total_memory"]) for r in rows],
        },
    )


_COUNTS = (
    "speed_mbps",
    "rx_errors",
    "tx_errors",
    "fcs_errors",
    "rx_drops",
    "tx_drops",
    "link_downs",
    "rx_packets",
    "tx_packets",
)
_INSERT_HEALTH = text(f"""
    INSERT INTO interface_health
        (time, tenant_id, device_id, uptime_s, interface, oper_up, {", ".join(_COUNTS)})
    SELECT :time, CAST(:tenant_id AS uuid), CAST(:device_id AS uuid), CAST(:uptime_s AS bigint),
           r.interface, r.oper_up, {", ".join("r." + c for c in _COUNTS)}
    FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
        interface text, oper_up boolean, {", ".join(c + " bigint" for c in _COUNTS)})
    WHERE r.interface = ANY(CAST(:moved AS text[]))
       -- The newest row is not the one remembered: rows were lost or stored unseen.
       OR (SELECT time FROM interface_health
           WHERE tenant_id = CAST(:tenant_id AS uuid) AND device_id = CAST(:device_id AS uuid)
           ORDER BY time DESC LIMIT 1) IS DISTINCT FROM CAST(:newest AS timestamptz)
""")


def _health_rows(interfaces: list) -> list[dict]:
    """Link health readings as sent. Anything that is not a plain count is unknown, never zero.

    An older poller sends none of these keys and gets no rows.
    """
    rows = []
    for iface in interfaces:
        name = iface.get("name")
        row = {"oper_up": iface.get("oper_up") if type(iface.get("oper_up")) is bool else None}
        for key in _COUNTS:
            value = iface.get(key)
            row[key] = value if type(value) is int and 0 <= value < 2**63 else None
        if isinstance(name, str) and name and any(v is not None for v in row.values()):
            rows.append({"interface": name, **row})
    return rows


# A late poll was stored after polls that read an older row. Store that row again at the
# first poll after the late one, so those polls do not read as the late one. Packets and
# uptime are left unknown: they were not kept for that poll.
_RESTORE = text(f"""
    INSERT INTO interface_health
        (time, tenant_id, device_id, interface, oper_up, {", ".join(link_health.STORED[1:])})
    SELECT COALESCE((SELECT min(m.time) FROM interface_metrics m
                     WHERE m.tenant_id = h.tenant_id AND m.device_id = h.device_id
                       AND m.interface = h.interface AND m.time > :time), :seen),
           h.tenant_id, h.device_id, h.interface, h.oper_up,
           {", ".join("h." + c for c in link_health.STORED[1:])}
    FROM unnest(CAST(:names AS text[]), CAST(:times AS timestamptz[])) AS was(interface, at)
    JOIN interface_health h
      ON h.tenant_id = CAST(:tenant_id AS uuid) AND h.device_id = CAST(:device_id AS uuid)
     AND h.interface = was.interface AND h.time = was.at
""")


async def _judge_health(tenant_id, device_id, at, rows: list):
    """What link health keeps of one poll, and the memory it was judged against."""
    redis = None
    try:
        from app.services import alert_evaluator

        redis = await alert_evaluator._get_redis()
        return *await link_health.keep(redis, tenant_id, device_id, at, rows), redis
    except Exception as err:
        # Without the memory every row is stored. The poll itself must not be lost.
        logger.debug("link health memory unavailable: %s", err)
        return [row["interface"] for row in rows], None, {}, None, None


_INTACT = text("""
    SELECT CAST(p.device_id AS text)
    FROM unnest(CAST(:tenants AS uuid[]), CAST(:devices AS uuid[]), CAST(:newest AS timestamptz[]))
        AS p(tenant_id, device_id, newest)
    WHERE (SELECT time FROM interface_health h
           WHERE h.tenant_id = p.tenant_id AND h.device_id = p.device_id
           ORDER BY time DESC LIMIT 1) IS NOT DISTINCT FROM p.newest
""")


async def _intact(session, polls) -> set[str]:
    """The devices whose newest stored row is the one remembered."""
    tenants, devices, newest = map(list, zip(*polls))
    found = await session.execute(_INTACT, dict(tenants=tenants, devices=devices, newest=newest))
    return set(found.scalars())


async def _store_health(session, tenant_id, device_id, at, uptime, rows: list, was) -> None:
    """Store the link health rows whose readings moved since the last one stored.

    One statement, as before. It stores the interfaces named, or every interface when the
    table's newest row for the device is not the one remembered.
    """
    moved, newest, back, seen, redis = was
    stored = await session.execute(
        _INSERT_HEALTH,
        {
            "time": at,
            "tenant_id": tenant_id,
            "device_id": device_id,
            "uptime_s": _parse_uptime(uptime) if isinstance(uptime, str) else None,
            "rows": json.dumps(rows),
            "moved": moved,
            "newest": newest,
        },
    )
    if back:
        await session.execute(
            _RESTORE,
            {
                "time": at,
                "seen": seen,
                "tenant_id": tenant_id,
                "device_id": device_id,
                "names": list(back),
                "times": list(back.values()),
            },
        )
    if redis is not None and stored.rowcount != len(moved):
        # The table did not end where the memory said. Start afresh with the next poll.
        try:
            await link_health.forget(redis, tenant_id, device_id)
        except Exception as err:
            logger.debug("link health memory not cleared: %s", err)


async def _insert_interface_metrics(session, *events: dict) -> None:
    """Insert per-interface traffic counters. At most one event for each device."""
    # A device may have no interfaces (unlikely but safe to skip)
    polls = [
        (d, parse_timestamp(d.get("collected_at")), d["interfaces"])
        for d in events
        if d.get("interfaces")
    ]
    if not polls:
        return

    await insert_metric_rows(
        session,
        """
            INSERT INTO interface_metrics
                (time, device_id, tenant_id, interface, rx_bytes, tx_bytes, rx_bps, tx_bps)
            VALUES
                (:time, :device_id, :tenant_id, :interface, :rx_bytes, :tx_bytes, NULL, NULL)
        """,
        (
            {
                "time": collected_at,
                "device_id": data.get("device_id"),
                "tenant_id": data.get("tenant_id"),
                "interface": iface.get("name"),
                "rx_bytes": iface.get("rx_bytes"),
                "tx_bytes": iface.get("tx_bytes"),
            }
            for data, collected_at, interfaces in polls
            for iface in interfaces
        ),
    )
    readings = [
        (data.get("tenant_id"), data.get("device_id"), at, data.get("uptime"), rows)
        for data, at, interfaces in polls
        if (rows := _health_rows(interfaces))
    ]
    kept = await asyncio.gather(*(_judge_health(t, d, at, rows) for t, d, at, _, rows in readings))
    # Most polls repeat the one before and store nothing. Ask for all of those at once
    # whether the table still ends where the memory says.
    quiet = [
        (tenant, device, was[1])
        for (tenant, device, *_), was in zip(readings, kept)
        if len(readings) > 1 and not was[0] and not was[2]
    ]
    intact = await _intact(session, quiet) if quiet else set()
    for (tenant, device, at, uptime, rows), was in zip(readings, kept):
        if device not in intact:
            await _store_health(session, tenant, device, at, uptime, rows, was)
    # RouterOS states the number that flows carry for each interface. A changed name restarts
    # since, so older flows are never shown under a name the number did not have then.
    numbered = [
        (data.get("tenant_id"), data.get("device_id"), collected_at, i["index"], i["name"])
        for data, collected_at, interfaces in polls
        for i in interfaces
        if type(i.get("index")) is int
        and i["index"] > 0
        and isinstance(i.get("name"), str)
        and i["name"]
    ]
    if numbered:
        tenants, devices, times, indexes, names = map(list, zip(*numbered))
        await session.execute(
            text("""
                INSERT INTO flow_interfaces (tenant_id, device_id, if_index, name, since)
                SELECT t, d, i, n, at
                FROM unnest(CAST(:tenants AS uuid[]), CAST(:devices AS uuid[]),
                            CAST(:times AS timestamptz[]), CAST(:indexes AS bigint[]),
                            CAST(:names AS text[])) AS u(t, d, at, i, n)
                -- A conflict locks the row and writes to the log even when nothing changes.
                WHERE NOT EXISTS (
                    SELECT FROM flow_interfaces f
                    WHERE f.tenant_id = u.t AND f.device_id = u.d
                      AND f.if_index = u.i AND f.name = u.n)
                ON CONFLICT (tenant_id, device_id, if_index) DO UPDATE
                    SET name = excluded.name, since = excluded.since
                    WHERE flow_interfaces.name <> excluded.name
                      AND flow_interfaces.since < excluded.since
            """),
            {
                "tenants": tenants,
                "devices": devices,
                "times": times,
                "indexes": indexes,
                "names": names,
            },
        )


async def _insert_wireless_metrics(session, *events: dict) -> None:
    """Insert per-wireless-interface aggregated client stats into wireless_metrics."""
    # A device may have no wireless interfaces
    polls = [
        (d, parse_timestamp(d.get("collected_at")), d["wireless"])
        for d in events
        if d.get("wireless")
    ]
    if not polls:
        return

    await insert_metric_rows(
        session,
        """
            INSERT INTO wireless_metrics
                (time, device_id, tenant_id, interface, client_count, avg_signal, ccq, frequency)
            VALUES
                (:time, :device_id, :tenant_id, :interface,
                 :client_count, :avg_signal, :ccq, :frequency)
        """,
        (
            {
                "time": collected_at,
                "device_id": data.get("device_id"),
                "tenant_id": data.get("tenant_id"),
                "interface": wif.get("interface"),
                "client_count": wif.get("client_count"),
                "avg_signal": wif.get("avg_signal") or None if wif.get("client_count") else None,
                "ccq": wif.get("ccq") if wif.get("client_count") else None,
                "frequency": wif.get("frequency") or None,
            }
            for data, collected_at, wireless in polls
            for wif in wireless
        ),
    )


async def _insert_snmp_custom_metrics(session, data: dict) -> None:
    """Insert custom SNMP OID metrics into snmp_metrics hypertable."""
    metrics = data.get("metrics")
    if not metrics:
        logger.warning("snmp_custom event missing 'metrics' field — skipping")
        return

    device_id = data.get("device_id")
    tenant_id = data.get("tenant_id")
    collected_at = parse_timestamp(data.get("collected_at"))

    await insert_metric_rows(
        session,
        """
            INSERT INTO snmp_metrics
                (time, device_id, tenant_id, metric_name, metric_group,
                 value_numeric, value_text, oid, index_value)
            VALUES
                (:time, :device_id, :tenant_id, :metric_name, :metric_group,
                 :value_numeric, :value_text, :oid, :index_value)
        """,
        (
            {
                "time": collected_at,
                "device_id": device_id,
                "tenant_id": tenant_id,
                "metric_name": m.get("metric_name"),
                "metric_group": m.get("metric_group"),
                "value_numeric": m.get("value_numeric"),
                "value_text": m.get("value_text"),
                "oid": m.get("oid"),
                "index_value": m.get("index_value"),
            }
            for m in metrics
        ),
    )


# =============================================================================
# MAIN MESSAGE HANDLER
# =============================================================================


async def _write(session, msg):
    return (await _write_many(session, [msg]))[0]


async def _write_many(session, messages):
    """Store messages together, a few statements for each kind instead of a few for each one."""
    events = []
    for msg in messages:
        data = json.loads(msg.data)
        metric_type = data.get("type")
        if not metric_type or not data.get("device_id"):
            logger.warning("device.metrics event missing 'type' or 'device_id' — skipping")
            data = None
        elif metric_type not in _STORE:
            logger.warning("Unknown metric type '%s' — NAKing for redelivery", metric_type)
            raise ValueError("unknown metric type")
        events.append(data)

    # A statement takes each device once. A second poll of a device goes in the next round,
    # so the later one is stored and compared after the earlier.
    rounds, times = [], Counter()
    for data in filter(None, events):
        key = (data["type"], data["device_id"])
        if times[key] == len(rounds):
            rounds.append({})
        rounds[times[key]].setdefault(data["type"], []).append(data)
        times[key] += 1

    devices = sorted({device for _, device in times})
    if len(devices) > 1:
        # Status events lock device rows too, in this order. Taking them all first means no
        # later statement can wait for one while holding another.
        await session.execute(
            text("""SELECT 1 FROM devices WHERE id = ANY(CAST(:devices AS uuid[]))
                ORDER BY id FOR NO KEY UPDATE"""),
            {"devices": devices},
        )
    for kinds in rounds:
        for metric_type, group in kinds.items():
            await _STORE[metric_type](session, *group)

    from app.services import alert_evaluator

    states = alert_evaluator.BatchAlertStates(devices) if len(events) > 1 else None

    def after(data):
        device_id, metric_type = data["device_id"], data["type"]

        async def after_commit():
            # Alert evaluation — non-fatal; metric write is the primary operation
            try:
                await alert_evaluator.evaluate(
                    device_id=device_id,
                    tenant_id=data.get("tenant_id", ""),
                    metric_type=metric_type,
                    data=data,
                    alert_state=states,
                )
            except Exception as eval_err:
                logger.warning("Alert evaluation failed for device %s: %s", device_id, eval_err)

            logger.debug(
                "device.metrics processed",
                extra={"device_id": device_id, "type": metric_type},
            )

        return after_commit

    return [after(data) if data else None for data in events]


async def _each_snmp_custom(session, *events: dict) -> None:
    for data in events:
        await _insert_snmp_custom_metrics(session, data)


_STORE = {
    "health": _insert_health_metrics,
    "interfaces": _insert_interface_metrics,
    "wireless": _insert_wireless_metrics,
    "snmp_custom": _each_snmp_custom,
}


async def on_device_metrics(msg):
    await process([msg], AdminAsyncSessionLocal, _write)


# Metrics are most of what the poller sends. Each step of storing them waits its turn behind
# the other consumers of this worker, so several devices are kept in progress. Each lane
# holds a connection of the pool those consumers share.
LANES = 3
# A device is polled every ten seconds at most. Half a second more changes nothing it shows.
GATHER = 0.5


async def start_metrics_subscriber():
    return await subscribe(
        "device.metrics.>",
        "api-metrics-consumer",
        AdminAsyncSessionLocal,
        _write,
        write_many=_write_many,
        lanes=LANES,
        gather=GATHER,
    )


stop_metrics_subscriber = stop
