"""The streams the poller publishes to, made here when the API starts first.

On a new installation nothing else has made them yet. Without them every subscriber gave
up after half a minute, one after the other, and readings were not stored until a restart.
The poller brings an existing stream up to date, so this only fills in a missing one.
"""

import nats
from nats.js.api import StreamConfig
from nats.js.errors import NotFoundError

from app.config import settings

# The same as in poller/internal/bus/publisher.go. A test compares the two.
STREAMS = (
    StreamConfig(
        name="DEVICE_EVENTS",
        subjects=[
            "device.status.>",
            "device.metrics.>",
            "device.interfaces.>",
            "device.firmware.>",
            "device.credential_changed.>",
            "config.changed.>",
            "config.snapshot.>",
            "config.push.rollback.>",
            "config.push.alert.>",
            "audit.session.end.>",
        ],
        max_age=24 * 3600,
        max_bytes=64 * 1024 * 1024,
    ),
    StreamConfig(
        name="WIRELESS_REGISTRATIONS",
        subjects=["wireless.registrations.>"],
        max_age=30 * 24 * 3600,
        max_bytes=128 * 1024 * 1024,
    ),
)


async def ensure_poller_streams() -> None:
    nc = await nats.connect(settings.NATS_URL, connect_timeout=5, max_reconnect_attempts=3)
    try:
        js = nc.jetstream()
        for stream in STREAMS:
            try:
                await js.stream_info(stream.name)
            except NotFoundError:
                await js.add_stream(stream)
    finally:
        await nc.close()
