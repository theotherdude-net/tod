"""Readings waiting for storage, late and discarded, as the broker itself reports them."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import nats
import pytest
from nats.js.api import ConsumerConfig, DiscardPolicy

from app.services import queue_health

BROKER = os.getenv("TEST_COLLECTOR_NATS_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not BROKER, reason="requires the test broker"),
]
LIMIT = 10  # messages the stream holds, as the size limit does in production


@pytest.fixture
async def queue(monkeypatch):
    nc = await nats.connect(BROKER)
    js = nc.jetstream()
    name = "QUEUE_" + uuid4().hex[:12].upper()
    monkeypatch.setattr(queue_health, "WATCHED", {(name, "store"): "readings", ("NONE", "x"): "y"})
    await js.add_stream(
        name=name, subjects=[f"{name}.*"], max_msgs=LIMIT, discard=DiscardPolicy.OLD
    )
    # A slow reader: it is given two messages and no more until it acknowledges one.
    sub = await js.subscribe(
        f"{name}.metrics",
        stream=name,
        durable="store",
        manual_ack=True,
        config=ConsumerConfig(max_ack_pending=2),
    )

    async def send(n, kind="metrics"):
        for _ in range(n):
            await js.publish(f"{name}.{kind}", b"{}")
        await asyncio.sleep(0.2)

    async def store(n):
        for _ in range(n):
            await (await sub.next_msg(timeout=2)).ack()
        await asyncio.sleep(0.2)

    async def look(after=timedelta()):
        return (await queue_health.look(js, datetime.now(UTC) + after))["readings"]

    try:
        yield dict(send=send, store=store, look=look)
    finally:
        await js.delete_stream(name)
        await nc.close()


async def test_stored_as_sent_is_neither_late_nor_lost(queue):
    await queue["send"](3)
    await queue["store"](3)
    assert await queue["look"](timedelta(hours=1)) == (timedelta(), False)


async def test_waiting_readings_are_as_late_as_the_oldest(queue):
    await queue["send"](5)
    late, lost = await queue["look"](timedelta(minutes=10))
    assert timedelta(minutes=10) <= late < timedelta(minutes=11) and not lost


async def test_unread_readings_pushed_out_are_lost(queue):
    await queue["send"](LIMIT)
    assert not (await queue["look"]())[1]  # full, and nothing pushed out yet
    await queue["send"](6)
    assert (await queue["look"]())[1]


async def test_catching_up_ends_the_loss(queue):
    await queue["send"](LIMIT + 6)
    await queue["store"](LIMIT)
    assert not (await queue["look"]())[1]


async def test_other_traffic_filling_the_stream_is_not_a_loss(queue):
    await queue["send"](2)
    await queue["store"](2)
    await queue["send"](LIMIT * 3, "status")
    assert not (await queue["look"]())[1]
    await queue["send"](1)
    assert not (await queue["look"]())[1]
