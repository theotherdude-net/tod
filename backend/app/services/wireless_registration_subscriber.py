"""NATS JetStream subscriber for per-client wireless registration events.

Subscribes to wireless.registrations.> on the WIRELESS_REGISTRATIONS stream
and inserts per-client rows into the wireless_registrations hypertable and
RF monitor stats into the rf_monitor_stats hypertable.

Uses AdminAsyncSessionLocal (superuser bypass RLS) since registration data
arrives from the Go poller without tenant context in the DB session.
"""

import json
import logging

from app.database import AdminAsyncSessionLocal
from app.services.metric_ingestion import insert_metric_rows, parse_timestamp
from app.services.telemetry_consumer import stop, subscribe

logger = logging.getLogger(__name__)


# =============================================================================
# INSERT HANDLERS
# =============================================================================


async def _insert_registrations(session, *events: dict) -> None:
    """Insert per-client wireless registration rows into wireless_registrations."""
    polls = [
        (d, parse_timestamp(d.get("collected_at")), d["registrations"])
        for d in events
        if d.get("registrations")
    ]
    if not polls:
        return

    await insert_metric_rows(
        session,
        """
            INSERT INTO wireless_registrations
                (time, device_id, tenant_id, interface, mac_address, signal_strength,
                 tx_ccq, tx_rate, rx_rate, uptime, distance, last_ip,
                 tx_signal_strength, bytes)
            VALUES
                (:time, :device_id, :tenant_id, :interface, :mac_address, :signal_strength,
                 :tx_ccq, :tx_rate, :rx_rate, :uptime, :distance, :last_ip,
                 :tx_signal_strength, :bytes)
        """,
        (
            {
                "time": collected_at,
                "device_id": data.get("device_id"),
                "tenant_id": data.get("tenant_id"),
                "interface": reg.get("interface"),
                "mac_address": reg.get("mac_address"),
                "signal_strength": reg.get("signal_strength"),
                "tx_ccq": reg.get("tx_ccq"),
                "tx_rate": reg.get("tx_rate"),
                "rx_rate": reg.get("rx_rate"),
                "uptime": reg.get("uptime"),
                "distance": reg.get("distance"),
                "last_ip": reg.get("last_ip"),
                "tx_signal_strength": reg.get("tx_signal_strength"),
                "bytes": reg.get("bytes"),
            }
            for data, collected_at, registrations in polls
            for reg in registrations
        ),
    )


async def _insert_rf_stats(session, *events: dict) -> None:
    """Insert per-interface RF monitor stats into rf_monitor_stats."""
    polls = [
        (d, parse_timestamp(d.get("collected_at")), d["rf_stats"])
        for d in events
        if d.get("rf_stats")
    ]
    if not polls:
        return

    await insert_metric_rows(
        session,
        """
            INSERT INTO rf_monitor_stats
                (time, device_id, tenant_id, interface, noise_floor, channel_width,
                 tx_power, registered_clients)
            VALUES
                (:time, :device_id, :tenant_id, :interface, :noise_floor, :channel_width,
                 :tx_power, :registered_clients)
        """,
        (
            {
                "time": collected_at,
                "device_id": data.get("device_id"),
                "tenant_id": data.get("tenant_id"),
                "interface": stat.get("interface"),
                "noise_floor": stat.get("noise_floor"),
                "channel_width": stat.get("channel_width"),
                "tx_power": stat.get("tx_power"),
                "registered_clients": stat.get("registered_clients"),
            }
            for data, collected_at, rf_stats in polls
            for stat in rf_stats
        ),
    )


# =============================================================================
# MAIN MESSAGE HANDLER
# =============================================================================


async def _write(session, msg):
    return (await _write_many(session, [msg]))[0]


async def _write_many(session, messages):
    """Store the clients and radio figures of several devices together."""
    events = []
    for msg in messages:
        data = json.loads(msg.data)
        if data.get("device_id"):
            events.append(data)
        else:
            logger.warning("wireless.registrations event missing 'device_id' — skipping")
    await _insert_registrations(session, *events)
    await _insert_rf_stats(session, *events)
    return [None] * len(messages)


async def start_wireless_registration_subscriber():
    return await subscribe(
        "wireless.registrations.>",
        "api-wireless-reg-consumer",
        AdminAsyncSessionLocal,
        _write,
        stream="WIRELESS_REGISTRATIONS",
        write_many=_write_many,
        gather=0.5,
    )


stop_wireless_registration_subscriber = stop
