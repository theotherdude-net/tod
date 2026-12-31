"""Two API workers start the same version 10 reader against a real broker."""

import asyncio
import logging
import os
import time
from uuid import uuid4

import nats
import pytest

from app.config import settings
from app.services import telemetry_consumer

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
BROKER = os.getenv("TEST_COLLECTOR_NATS_URL")
LOG = "app.services.telemetry_consumer"


class Session:
    """Stands in for the database: these tests are about delivery, not storage."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def commit(self):
        return None


@pytest.fixture
async def broker(monkeypatch):
    monkeypatch.setattr(settings, "NATS_URL", BROKER)
    nc = await nats.connect(BROKER)
    js = nc.jetstream()
    name = "SHARED_" + uuid4().hex[:12].upper()
    subject = f"shared.{name}"
    await js.add_stream(name=name, subjects=[subject + ".*"])
    tasks = []

    def worker(seen):
        async def write(session, msg):
            seen.append(msg.data.decode())

        task = asyncio.create_task(
            telemetry_consumer.subscribe(
                subject + ".*",
                "api-" + name.lower(),
                Session,
                write,
                stream=name,
                max_deliver=5,
                standby=True,
            )
        )
        tasks.append(task)
        return task

    async def send(*bodies):
        for body in bodies:
            await js.publish(f"{subject}.{body.split('-')[0]}", body.encode())

    async def settled(condition, seconds=10):
        for _ in range(int(seconds * 20)):
            if condition():
                return True
            await asyncio.sleep(0.05)
        return False

    try:
        yield dict(worker=worker, send=send, settled=settled)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
            try:
                await telemetry_consumer.stop(await task)
            except BaseException:
                pass
        await js.delete_stream(name)
        await nc.close()


def by_subject(bodies):
    """Each subject's messages in the order handled. A batch is handled subject by subject,
    so the order between two subjects is not fixed; the order within one is."""
    found = {}
    for body in bodies:
        found.setdefault(body.split("-")[0], []).append(body)
    return found


def said(caplog, word):
    return [r.getMessage() for r in caplog.records if r.name == LOG and word in r.getMessage()]


@pytest.mark.skipif(not BROKER, reason="requires the test broker")
async def test_second_worker_stands_by_silently_and_takes_over(broker, caplog):
    b = broker
    caplog.set_level(logging.INFO, logger=LOG)
    first, second = [], []
    reader = await asyncio.wait_for(b["worker"](first), 10)
    two = b["worker"](second)
    await asyncio.sleep(3)
    # The second worker waits. It has not failed and has said so once.
    assert not two.done()
    assert len(said(caplog, "Reading")) == 1 and len(said(caplog, "Standing by")) == 1

    sent = [f"{key}-{n}" for n in range(40) for key in ("a", "b", "c")]
    await b["send"](*sent)
    assert await b["settled"](lambda: len(first) >= len(sent))
    # One reader, so each subject's messages are handled in the order they were sent.
    assert by_subject(first) == by_subject(sent) and second == []

    # The reader goes away. Messages sent while nobody reads are kept for the next reader.
    await telemetry_consumer.stop(reader)
    gone = time.monotonic()
    later = [f"d-{n}" for n in range(20)]
    await b["send"](*later)
    took_over = await asyncio.wait_for(two, 45)
    assert await b["settled"](lambda: len(second) >= len(later), 45), (first, second)
    print(
        f"OBSERVED take-over: first later message handled {time.monotonic() - gone:.1f} s after the reader stopped"
    )
    await asyncio.sleep(1)
    # Nothing lost, nothing handled twice, by either worker.
    assert second == later and by_subject(first) == by_subject(sent)
    # Still one line each for the whole exchange, plus the second worker's own "Reading".
    assert len(said(caplog, "Standing by")) == 1 and len(said(caplog, "Reading")) == 2
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    await telemetry_consumer.stop(took_over)


def looking_together(monkeypatch):
    """Make workers that look at the consumer at the same moment all see the same answer."""
    connect = nats.connect
    gate = asyncio.Barrier(2)

    async def together(*args, **kwargs):
        nc = await connect(*args, **kwargs)
        make = nc.jetstream

        def jetstream():
            js = make()
            look = js._jsm.consumer_info

            async def consumer_info(*a, **k):
                info = await look(*a, **k)
                try:
                    # Hold the answer until the other worker has its own, or a second passes.
                    await asyncio.wait_for(gate.wait(), 1)
                except (TimeoutError, asyncio.BrokenBarrierError):
                    await gate.reset()
                return info

            js._jsm.consumer_info = js.consumer_info = consumer_info
            return js

        nc.jetstream = jetstream
        return nc

    monkeypatch.setattr(telemetry_consumer.nats, "connect", together)


@pytest.mark.skipif(not BROKER, reason="requires the test broker")
async def test_two_workers_starting_together_leave_one_reader(broker, monkeypatch):
    b = broker
    # The consumer exists and nobody reads it, as after a restart of the API.
    await telemetry_consumer.stop(await asyncio.wait_for(b["worker"]([]), 10))
    looking_together(monkeypatch)
    first, second = [], []
    one, two = b["worker"](first), b["worker"](second)
    await asyncio.sleep(4)
    sent = [f"{key}-{n}" for n in range(10) for key in ("a", "b", "c")]
    await b["send"](*sent)
    assert await b["settled"](lambda: len(first) + len(second) >= len(sent))
    await asyncio.sleep(1)
    # One of them reads. The other has nothing, and nothing was handled twice.
    idle, reading = sorted([first, second], key=len)
    assert idle == [] and by_subject(reading) == by_subject(sent)
    assert sorted([one.done(), two.done()]) == [False, True]


@pytest.mark.skipif(not BROKER, reason="requires the test broker")
async def test_reader_that_comes_back_after_being_replaced_does_not_read_again(
    broker, monkeypatch, caplog
):
    b = broker
    caplog.set_level(logging.INFO, logger=LOG)
    monkeypatch.setattr(telemetry_consumer, "STANDBY", 0.3)
    first, second = [], []
    reader = await asyncio.wait_for(b["worker"](first), 10)
    two = b["worker"](second)
    await asyncio.sleep(1)
    assert not two.done()
    # The reader's connection breaks. Its client reconnects by itself two seconds later.
    reader.nc._transport.close()
    await asyncio.wait_for(two, 10)
    assert await b["settled"](lambda: reader.nc.is_connected, 15)
    await asyncio.sleep(1)
    sent = [f"{key}-{n}" for n in range(10) for key in ("a", "b", "c")]
    await b["send"](*sent)
    assert await b["settled"](lambda: len(first) + len(second) >= len(sent))
    await asyncio.sleep(1)
    assert first == [] and by_subject(second) == by_subject(sent)
    # The worker that was replaced has said so, once.
    assert len(said(caplog, "Replaced")) == 1
