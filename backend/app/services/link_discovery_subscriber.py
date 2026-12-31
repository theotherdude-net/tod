"""NATS JetStream subscriber for wireless link discovery.

Subscribes to wireless.registrations.> on the WIRELESS_REGISTRATIONS stream
using a SEPARATE durable consumer from the wireless_registration_subscriber.
Both consumers independently process the same messages.

Resolves client MAC addresses against the device_interfaces table to discover
AP-CPE relationships, manages link state transitions (active/degraded/down/stale),
and tracks missed polls for link health.

Uses AdminAsyncSessionLocal (superuser bypass RLS) since registration data
arrives from the Go poller without tenant context in the DB session.
"""

import json
import logging
from collections import Counter

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services.telemetry_consumer import stop, subscribe

logger = logging.getLogger(__name__)

# Configurable thresholds for link state transitions
DEGRADED_SIGNAL_THRESHOLD = -80  # dBm — signals weaker than this mark link as degraded
CONSECUTIVE_MISS_THRESHOLD = 3  # Missed polls before marking link as down
STALE_HOURS = 24  # Hours after down before marking link as stale


# A client is known by the hardware address of one of its own interfaces. Both writers store
# lower case (interface_subscriber.py and the poller's normalizeMACAddress), so the column
# itself is compared and idx_device_interfaces_mac answers.
_KNOWN = text("""
    SELECT DISTINCT ON (i.tenant_id, i.mac_address)
        CAST(i.tenant_id AS text), i.mac_address, CAST(i.device_id AS text)
    FROM unnest(CAST(:tenants AS uuid[]), CAST(:macs AS text[])) AS c(tenant_id, mac)
    JOIN device_interfaces i ON i.mac_address = c.mac AND i.tenant_id = c.tenant_id
""")
_LINK = text("""
    INSERT INTO wireless_links
        (id, ap_device_id, cpe_device_id, tenant_id, interface, client_mac,
         signal_strength, tx_ccq, tx_rate, rx_rate, state, missed_polls,
         discovered_at, last_seen, updated_at)
    VALUES
        (gen_random_uuid(), :ap_device_id, :cpe_device_id, :tenant_id,
         :interface, :client_mac, :signal_strength, :tx_ccq, :tx_rate, :rx_rate,
         CASE WHEN CAST(:signal_strength AS int) IS NULL THEN 'active'
              WHEN CAST(:signal_strength AS int) < :degraded_threshold THEN 'degraded'
              ELSE 'active' END,
         0, NOW(), NOW(), NOW())
    ON CONFLICT (ap_device_id, cpe_device_id) DO UPDATE SET
        interface = EXCLUDED.interface,
        client_mac = EXCLUDED.client_mac,
        signal_strength = EXCLUDED.signal_strength,
        tx_ccq = EXCLUDED.tx_ccq,
        tx_rate = EXCLUDED.tx_rate,
        rx_rate = EXCLUDED.rx_rate,
        state = EXCLUDED.state,
        missed_polls = 0,
        last_seen = NOW(),
        updated_at = NOW()
""")
# A link its access point did not report misses a poll. After enough of them it is down, and
# after a day down it is stale.
_MISSED = text("""
    UPDATE wireless_links l SET
        missed_polls = CASE WHEN l.state = 'down' THEN l.missed_polls ELSE l.missed_polls + 1 END,
        state = CASE WHEN l.state = 'down' THEN 'stale'
                     WHEN l.missed_polls + 1 >= :miss_threshold THEN 'down'
                     ELSE l.state END,
        updated_at = NOW()
    FROM unnest(CAST(:aps AS uuid[]), CAST(:tenants AS uuid[])) AS a(id, tenant_id)
    WHERE l.ap_device_id = a.id AND l.tenant_id = a.tenant_id
      AND (l.state NOT IN ('down', 'stale')
               AND NOT EXISTS (SELECT FROM unnest(CAST(:seen_aps AS uuid[]),
                                                  CAST(:seen_clients AS uuid[])) AS s(ap, client)
                               WHERE s.ap = l.ap_device_id AND s.client = l.cpe_device_id)
           OR l.state = 'down' AND l.last_seen < NOW() - make_interval(hours => :stale_hours))
""")


async def _write(session, msg):
    return (await _write_many(session, [msg]))[0]


async def _write_many(session, messages):
    """Update the links of several access points. A second report of one comes after the first."""
    rounds, times = [], Counter()
    for msg in messages:
        data = json.loads(msg.data)
        ap = data.get("device_id")
        if not ap:
            logger.warning("wireless.registrations event missing 'device_id' -- skipping")
        elif data.get("registrations"):
            if times[ap] == len(rounds):
                rounds.append([])
            rounds[times[ap]].append(data)
            times[ap] += 1
    for reports in rounds:
        await _update_links(session, reports)
    return [None] * len(messages)


async def _update_links(session, reports: list[dict]) -> None:
    clients = [
        (data, reg, mac)
        for data in reports
        for reg in data["registrations"]
        if (mac := (reg.get("mac_address") or "").lower())
    ]
    asked = sorted({(data["tenant_id"], mac) for data, _, mac in clients})
    known = {}
    if asked:
        found = await session.execute(
            _KNOWN, {"tenants": [t for t, _ in asked], "macs": [mac for _, mac in asked]}
        )
        known = {(tenant, mac): device for tenant, mac, device in found}
    # An address no device has stays in wireless_registrations, for the unknown client queries.
    links = [
        {
            "ap_device_id": data["device_id"],
            "cpe_device_id": known[data["tenant_id"], mac],
            "tenant_id": data["tenant_id"],
            "interface": reg.get("interface"),
            "client_mac": mac,
            "signal_strength": reg.get("signal_strength"),
            "tx_ccq": reg.get("tx_ccq"),
            "tx_rate": reg.get("tx_rate"),
            "rx_rate": reg.get("rx_rate"),
            "degraded_threshold": DEGRADED_SIGNAL_THRESHOLD,
        }
        for data, reg, mac in clients
        if (data["tenant_id"], mac) in known
    ]
    if links:
        await session.execute(_LINK, links)
    await session.execute(
        _MISSED,
        {
            "aps": [data["device_id"] for data in reports],
            "tenants": [data["tenant_id"] for data in reports],
            "seen_aps": [link["ap_device_id"] for link in links],
            "seen_clients": [link["cpe_device_id"] for link in links],
            "miss_threshold": CONSECUTIVE_MISS_THRESHOLD,
            "stale_hours": STALE_HOURS,
        },
    )


async def start_link_discovery_subscriber():
    return await subscribe(
        "wireless.registrations.>",
        "api-link-discovery-consumer",
        AdminAsyncSessionLocal,
        _write,
        stream="WIRELESS_REGISTRATIONS",
        write_many=_write_many,
        gather=0.5,
    )


stop_link_discovery_subscriber = stop
