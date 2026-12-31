"""NATS JetStream subscriber for device status events from the Go poller.

Subscribes to device.status.> and updates device records in PostgreSQL.
This is a system-level process that needs to update devices across all tenants,
so it uses the admin engine (bypasses RLS).
"""

import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services.telemetry_consumer import process, subscribe, stop

logger = logging.getLogger(__name__)


# Regex for RouterOS uptime strings like "42d14h23m15s", "14h23m15s", "23m15s", "3w2d"
_UPTIME_RE = re.compile(r"(?:(\d+)w)?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")


def _parse_uptime(raw: str) -> int | None:
    """Parse a RouterOS uptime string into total seconds."""
    if not raw:
        return None
    m = _UPTIME_RE.fullmatch(raw)
    if not m:
        return None
    weeks = int(m.group(1) or 0)
    days = int(m.group(2) or 0)
    hours = int(m.group(3) or 0)
    minutes = int(m.group(4) or 0)
    seconds = int(m.group(5) or 0)
    total = weeks * 604800 + days * 86400 + hours * 3600 + minutes * 60 + seconds
    return total if total > 0 else None


def _read(data: dict) -> dict | None:
    """The values one status event stores, or None when it names no device or status."""
    if not data.get("device_id") or not data.get("status"):
        logger.warning("Received device.status event with missing device_id or status — skipping")
        return None
    last_seen = None
    if raw := data.get("last_seen"):
        try:
            last_seen = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            last_seen = datetime.now(timezone.utc)

    # A device that answered with a certificate other than its pinned one
    # is reported as offline with this error kind. The poller sent it no
    # login. See TOD-SEC-001 and poller/internal/device/pin.go.
    pinned = data.get("tls_pinned_fingerprint") or None
    observed = data.get("tls_observed_fingerprint") or None
    changed = data["status"] == "offline" and data.get("error_kind") == "certificate_changed"
    return {
        "device_id": data["device_id"],
        "status": data["status"],
        "routeros_version": data.get("routeros_version"),
        "major_version": data.get("major_version"),
        "board_name": data.get("board_name"),
        "serial_number": data.get("serial_number") or None,
        "firmware_version": data.get("firmware_version") or None,
        "uptime_seconds": _parse_uptime(data.get("uptime", "")),
        "last_seen": last_seen.isoformat() if last_seen else None,
        "cert_changed": bool(changed and pinned and observed),
        "tls_pinned": pinned,
        "tls_observed": observed,
        "tls_observed_cert": data.get("tls_observed_cert_fingerprint") or None,
    }


# The certificate columns: set while the device presents another certificate than the pin the
# poller compared against (a late event about a pin that has since been replaced is ignored),
# cleared when the device is online again, otherwise left alone.
_UPDATE = text("""
    WITH event AS (
        SELECT * FROM jsonb_to_recordset(CAST(:events AS jsonb)) AS e(
            device_id uuid, status text, routeros_version text, major_version integer,
            board_name text, serial_number text, firmware_version text, uptime_seconds integer,
            last_seen timestamptz, cert_changed boolean, tls_pinned text, tls_observed text,
            tls_observed_cert text)
    ), prev AS (
        SELECT id, tls_cert_changed_at
        FROM devices WHERE id IN (SELECT device_id FROM event)
        -- Not FOR UPDATE: that would wait for every log or flow being stored.
        ORDER BY id FOR NO KEY UPDATE
    )
    UPDATE devices d SET
        status = e.status,
        routeros_version = COALESCE(e.routeros_version, d.routeros_version),
        routeros_major_version = COALESCE(e.major_version, d.routeros_major_version),
        model = COALESCE(e.board_name, d.model),
        serial_number = COALESCE(e.serial_number, d.serial_number),
        firmware_version = COALESCE(e.firmware_version, d.firmware_version),
        uptime_seconds = COALESCE(e.uptime_seconds, d.uptime_seconds),
        last_seen = COALESCE(e.last_seen, d.last_seen),
        tls_observed_fingerprint = CASE
            WHEN e.cert_changed AND d.tls_pin_fingerprint = e.tls_pinned THEN e.tls_observed
            WHEN e.status = 'online' THEN NULL
            ELSE d.tls_observed_fingerprint END,
        tls_observed_cert_fingerprint = CASE
            WHEN e.cert_changed AND d.tls_pin_fingerprint = e.tls_pinned THEN e.tls_observed_cert
            WHEN e.status = 'online' THEN NULL
            ELSE d.tls_observed_cert_fingerprint END,
        tls_cert_changed_at = CASE
            WHEN e.cert_changed AND d.tls_pin_fingerprint = e.tls_pinned THEN CASE
                WHEN d.tls_observed_fingerprint = e.tls_observed
                    THEN COALESCE(d.tls_cert_changed_at, NOW())
                ELSE NOW() END
            WHEN e.status = 'online' THEN NULL
            ELSE d.tls_cert_changed_at END,
        updated_at = NOW()
    FROM prev, event e
    WHERE d.id = prev.id AND e.device_id = d.id
    RETURNING CAST(d.id AS text), prev.tls_cert_changed_at, d.tls_cert_changed_at
""")


async def _write(session, msg):
    return (await _write_many(session, [msg]))[0]


async def _write_many(session, messages):
    """Store each status. Ask once, after the commit, which devices have an alert to resolve."""
    events = [json.loads(msg.data) for msg in messages]
    values = [_read(data) for data in events]

    # One statement takes a device once. A later status of the same device goes in the next.
    rounds, times, found = [], Counter(), [None] * len(events)
    for i, value in enumerate(values):
        if value is None:
            continue
        if times[value["device_id"]] == len(rounds):
            rounds.append([])
        rounds[times[value["device_id"]]].append(i)
        times[value["device_id"]] += 1
    for some in rounds:
        result = await session.execute(_UPDATE, {"events": json.dumps([values[i] for i in some])})
        rows = {row[0]: row[1:] for row in result.fetchall()}
        for i in some:
            found[i] = rows.get(str(values[i]["device_id"]))

    # An outage in this batch opens its alert after the question below was answered.
    changing = {v["device_id"] for v in values if v and v["status"] != "online"}
    alerting = None

    async def may_resolve(device_id):
        nonlocal alerting
        if len(messages) == 1 or device_id in changing:
            return True
        if alerting is None:
            from app.services import alert_evaluator

            alerting = await alert_evaluator.devices_with_open_alerts(times)
        return device_id in alerting

    return [
        _after(data, value, row, may_resolve) if value else None
        for data, value, row in zip(events, values, found)
    ]


def _after(data, value, row, may_resolve):
    device_id, status = value["device_id"], value["status"]
    was_cert_changed = bool(row and row[0] is not None)
    is_cert_changed = bool(row and row[1] is not None)

    async def after_commit():
        # The poll that pinned a certificate on first use says so once.
        new_pin = data.get("tls_new_pin_fingerprint") or None
        if row and status == "online" and new_pin and data.get("tenant_id"):
            from app.services.audit_service import log_action

            async with AdminAsyncSessionLocal() as audit_session:
                await log_action(
                    audit_session,
                    data["tenant_id"],
                    None,
                    "device_tls_pin_recorded",
                    resource_type="device",
                    resource_id=str(device_id),
                    device_id=device_id,
                    details={
                        "source": "first_use",
                        "fingerprint": new_pin,
                        "certificate_sha256": data.get("tls_new_pin_cert_fingerprint") or None,
                    },
                )

        # Alert evaluation for offline/online status changes — non-fatal
        try:
            from app.services import alert_evaluator

            tenant_id = data.get("tenant_id", "")
            if value["cert_changed"]:
                # Its own alert instead of the offline one: the device is
                # reachable, and "offline" would send the operator to look
                # for an outage.
                if is_cert_changed:
                    await alert_evaluator.evaluate_certificate_changed(
                        device_id, tenant_id, value["tls_observed_cert"]
                    )
            elif status == "offline":
                await alert_evaluator.evaluate_offline(device_id, tenant_id)
            elif status == "online":
                if was_cert_changed:
                    await alert_evaluator.resolve_certificate_changed(device_id)
                if await may_resolve(device_id):
                    await alert_evaluator.evaluate_online(device_id, tenant_id)
        except Exception as e:
            logger.warning(
                "Alert evaluation failed for device %s status=%s: %s", device_id, status, e
            )

        logger.info(
            "Device status updated",
            extra={
                "device_id": device_id,
                "status": status,
                "routeros_version": value["routeros_version"],
            },
        )

    return after_commit


async def on_device_status(msg):
    await process([msg], AdminAsyncSessionLocal, _write)


async def start_nats_subscriber():
    return await subscribe(
        "device.status.>",
        "api-status-consumer",
        AdminAsyncSessionLocal,
        _write,
        write_many=_write_many,
        gather=0.25,
    )


stop_nats_subscriber = stop
