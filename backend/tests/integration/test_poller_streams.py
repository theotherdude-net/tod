"""A new installation, where the API can start before the poller has made its streams."""

import json
import os

import nats
import pytest
from nats.js.errors import NotFoundError

from app.config import settings
from app.services.metrics_subscriber import start_metrics_subscriber, stop_metrics_subscriber
from app.services.poller_streams import STREAMS, ensure_poller_streams

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
BROKER = os.getenv("TEST_COLLECTOR_NATS_URL")


async def test_readings_are_subscribed_to_on_a_broker_the_poller_never_reached(monkeypatch):
    monkeypatch.setattr(settings, "NATS_URL", BROKER)
    nc = await nats.connect(BROKER)
    js = nc.jetstream()
    subscriber = None
    try:
        for s in STREAMS:
            try:
                await js.delete_stream(s.name)
            except NotFoundError:
                pass
        await ensure_poller_streams()
        subscriber = await start_metrics_subscriber()
        # Wait for the broker to process SUB before checking it from a different connection.
        await subscriber.nc.flush(timeout=1)
        assert (await js.consumer_info("DEVICE_EVENTS", "api-metrics-consumer")).push_bound

        # A second worker, or a restart, keeps the stream and what is in it.
        await js.publish("device.firmware.test", json.dumps({}).encode())
        held = (await js.stream_info("DEVICE_EVENTS")).state.messages
        await ensure_poller_streams()
        assert (await js.stream_info("DEVICE_EVENTS")).state.messages == held > 0
    finally:
        if subscriber:
            await stop_metrics_subscriber(subscriber)
        for s in STREAMS:
            await js.delete_stream(s.name)
        await nc.close()
