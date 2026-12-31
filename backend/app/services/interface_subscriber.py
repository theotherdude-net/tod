"""NATS JetStream subscriber for device interface data.

Subscribes to device.interfaces.> on the DEVICE_EVENTS stream and upserts
per-interface rows into the device_interfaces table for MAC-to-device
resolution during link discovery.

Uses AdminAsyncSessionLocal (superuser bypass RLS) since interface data
arrives from the Go poller without tenant context in the DB session.
"""

import json
import logging

from app.database import AdminAsyncSessionLocal
from app.services.telemetry_consumer import process, subscribe, stop
from app.services.metric_ingestion import insert_metric_rows

logger = logging.getLogger(__name__)


# =============================================================================
# MAIN MESSAGE HANDLER
# =============================================================================


async def _write(session, msg):
    data = json.loads(msg.data)
    device_id = data.get("device_id")

    if not device_id:
        logger.warning("device.interfaces event missing 'device_id' -- skipping")
        return

    tenant_id = data.get("tenant_id")
    interfaces = data.get("interfaces")

    if not interfaces:
        return

    await insert_metric_rows(
        session,
        """
            INSERT INTO device_interfaces
                (id, device_id, tenant_id, name, mac_address, type, running, updated_at)
            VALUES
                (gen_random_uuid(), :device_id, :tenant_id, :name, :mac_address,
                 :type, :running, NOW())
            ON CONFLICT (device_id, name)
            DO UPDATE SET
                mac_address = EXCLUDED.mac_address,
                type = EXCLUDED.type,
                running = EXCLUDED.running,
                updated_at = NOW()
        """,
        (
            {
                "device_id": device_id,
                "tenant_id": tenant_id,
                "name": iface.get("name", ""),
                "mac_address": iface["mac_address"].lower(),
                "type": iface.get("type", ""),
                "running": iface.get("running", False),
            }
            for iface in interfaces
            if iface.get("mac_address")
        ),
    )


async def on_device_interfaces(msg):
    await process([msg], AdminAsyncSessionLocal, _write)


async def start_interface_subscriber():
    return await subscribe(
        "device.interfaces.>", "api-interface-consumer", AdminAsyncSessionLocal, _write, gather=0.5
    )


stop_interface_subscriber = stop
