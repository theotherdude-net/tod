"""Durability, failure isolation and ordering for queued poller events."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.telemetry_consumer import TelemetryConsumer, process


def message(device):
    return SimpleNamespace(subject=f"device.status.{device}", ack=AsyncMock(), nak=AsyncMock())


@pytest.mark.asyncio
async def test_shared_commit_then_callbacks_in_delivery_order():
    events = [message(key) for key in ("b", "a", "b")]
    calls = []

    @asynccontextmanager
    async def session():
        async def commit():
            assert not any(e.ack.called for e in events)
            calls.append("commit")

        yield SimpleNamespace(commit=commit)

    async def write(db, msg):
        i = events.index(msg)
        calls.append(i)

        async def after():
            calls.append(f"after-{i}")

        return after

    await process(events, session, write)
    assert calls == [1, 0, 2, "commit", "after-0", "after-1", "after-2"]
    for event in events:
        event.ack.assert_awaited_once()
        event.nak.assert_not_called()


@pytest.mark.asyncio
async def test_bad_write_does_not_poison_neighbors():
    events = [message(str(i)) for i in range(3)]
    done = AsyncMock()

    async def write(db, msg):
        if msg is events[1]:
            raise ValueError("bad data")
        return done

    await process(events, AsyncMock, write)
    assert done.await_count == 2
    assert [e.ack.await_count for e in events] == [1, 0, 1]
    assert [e.nak.await_count for e in events] == [0, 1, 0]


@pytest.mark.asyncio
async def test_uncertain_commit_never_replayed_locally():
    session = AsyncMock()
    session.__aenter__.return_value.commit.side_effect = ConnectionError()
    events = [message("a"), message("b")]
    done = AsyncMock()
    write = AsyncMock(return_value=done)
    await process(events, lambda: session, write)
    assert write.await_count == 2
    done.assert_not_called()
    for event in events:
        event.ack.assert_not_called()
        event.nak.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_finishes_bounded_batch_and_leaves_unread_for_broker():
    entered = asyncio.Event()
    release = asyncio.Event()
    events = [message(str(i)) for i in range(40)]
    sub = SimpleNamespace(pending_msgs=39, next_msg=AsyncMock(side_effect=events))
    nc = AsyncMock()

    async def write(db, msg):
        entered.set()
        await release.wait()

    consumer = TelemetryConsumer(nc, sub, AsyncMock, write)
    await asyncio.wait_for(entered.wait(), 2)
    release.set()
    await consumer.close()
    assert sub.next_msg.await_count == 32
    assert sum(e.ack.await_count for e in events) == 32
    nc.flush.assert_awaited_once()
    nc.close.assert_awaited_once()


async def _drain(events, write, session=AsyncMock, **options):
    """Read the given events as one queued batch, then stop."""
    sub = SimpleNamespace(pending_msgs=len(events) - 1, next_msg=AsyncMock(side_effect=events))
    consumer = TelemetryConsumer(AsyncMock(), sub, session, write, **options)
    await asyncio.sleep(0)
    await asyncio.wait_for(consumer.close(), 5)


@pytest.mark.asyncio
async def test_lanes_overlap_devices_but_never_exceed_the_limit():
    events = [message(str(i)) for i in range(96)]
    running = most = 0

    async def write(db, msg):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.001)
        running -= 1

    await _drain(events, write, lanes=3)
    assert most == 3
    assert [e.ack.await_count for e in events] == [1] * 96


@pytest.mark.asyncio
async def test_lanes_keep_each_device_in_order_through_callbacks_and_acks():
    events = [message(key) for key in "abcabcaab"]
    seen = {"a": [], "b": [], "c": []}
    for i, event in enumerate(events):
        device = event.subject[-1]
        event.ack.side_effect = lambda d=device, i=i: seen[d].append(("ack", i))

    async def write(db, msg):
        i, device = events.index(msg), msg.subject[-1]
        await asyncio.sleep(0.001 * (9 - i))  # later messages would finish first
        seen[device].append(("write", i))

        async def after():
            await asyncio.sleep(0.001 * (9 - i))
            seen[device].append(("after", i))

        return after

    await _drain(events, write, lanes=3)
    for device, calls in seen.items():
        order = [i for i, event in enumerate(events) if event.subject[-1] == device]
        assert calls == [("write", i) for i in order] + [
            (step, i) for i in order for step in ("after", "ack")
        ]


@pytest.mark.asyncio
async def test_failed_commit_in_one_lane_leaves_the_others_stored():
    events = [message(str(i)) for i in range(96)]

    @asynccontextmanager
    async def session():
        wrote = []

        async def commit():
            if events[1] in wrote:
                raise ConnectionError

        yield SimpleNamespace(commit=commit, wrote=wrote)

    async def write(db, msg):
        db.wrote.append(msg)

    await _drain(events, write, session, lanes=3)
    # The lane that held the second message failed whole. The other two are stored.
    assert sum(e.ack.await_count for e in events) == 64
    assert sum(e.nak.await_count for e in events) == 32
    assert events[1].nak.await_count == 1 and not events[1].ack.called


@pytest.mark.asyncio
async def test_one_lane_unless_asked():
    events = [message(str(i)) for i in range(4)]
    commits = AsyncMock()

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(commit=commits)

    await _drain(events, AsyncMock(return_value=None), session)
    commits.assert_awaited_once()


@pytest.mark.asyncio
async def test_metrics_lanes_leave_connections_for_other_consumers(monkeypatch):
    from app.config import settings
    from app.services import metrics_subscriber

    monkeypatch.setattr(metrics_subscriber, "subscribe", AsyncMock())
    await metrics_subscriber.start_metrics_subscriber()
    asked = metrics_subscriber.subscribe.await_args.kwargs
    # Each lane holds one connection of a pool that every other consumer shares.
    assert 1 < asked["lanes"] < type(settings).model_fields["DB_ADMIN_POOL_SIZE"].default


@pytest.mark.asyncio
async def test_each_lane_takes_up_to_32_messages_and_no_more():
    events = [message(str(i)) for i in range(100)]
    sizes = []

    async def write_many(db, messages):
        sizes.append(len(messages))
        return [None] * len(messages)

    await _drain(events, AsyncMock(), lanes=3, write_many=write_many)
    assert sizes == [32, 32, 32]
    assert sum(e.ack.await_count for e in events) == 96


@pytest.mark.asyncio
async def test_messages_that_arrive_while_gathering_share_one_transaction():
    events, sizes = [message(str(i)) for i in range(5)], []
    sub = SimpleNamespace(pending_msgs=0, next_msg=AsyncMock(side_effect=events))

    async def write_many(db, messages):
        sizes.append(len(messages))
        sub.pending_msgs = 0
        return [None] * len(messages)

    consumer = TelemetryConsumer(
        AsyncMock(), sub, AsyncMock, AsyncMock(), write_many, lanes=3, gather=0.05
    )
    await asyncio.sleep(0.01)
    sub.pending_msgs = 4  # the rest arrive after the first was taken
    await asyncio.sleep(0.1)
    await consumer.close()
    assert sizes == [5]


@pytest.mark.asyncio
async def test_a_full_queue_is_not_kept_waiting():
    events = [message(str(i)) for i in range(32)]
    write = AsyncMock(return_value=None)
    async with asyncio.timeout(2):
        await _drain(events, write, gather=30)
    assert all(e.ack.await_count == 1 for e in events)


def test_lanes_open_only_for_what_one_cannot_take():
    from app.services.telemetry_consumer import split

    def sizes(n):
        return sorted(map(len, split([message(str(i)) for i in range(n)], 3)))

    assert [sizes(n) for n in (5, 32, 33, 96)] == [[5], [32], [16, 17], [32, 32, 32]]
