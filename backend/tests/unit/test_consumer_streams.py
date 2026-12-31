"""Existing poller streams keep their consumer settings when telemetry adds its own."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from nats.js import errors
from nats.js.api import ConsumerConfig

from app.services import telemetry_consumer


@pytest.fixture
def broker(monkeypatch):
    js = SimpleNamespace(subscribe=AsyncMock(return_value=SimpleNamespace()))
    inboxes = iter(f"inbox.{n}" for n in range(1, 99))
    nc = SimpleNamespace(jetstream=lambda: js, close=AsyncMock(), new_inbox=lambda: next(inboxes))
    monkeypatch.setattr(telemetry_consumer.nats, "connect", AsyncMock(return_value=nc))
    monkeypatch.setattr(telemetry_consumer, "TelemetryConsumer", MagicMock())
    return js


@pytest.mark.asyncio
async def test_existing_streams_unchanged(broker):
    await telemetry_consumer.subscribe("device.status.>", "api-status-consumer", None, None)
    broker.subscribe.assert_awaited_once_with(
        "device.status.>", stream="DEVICE_EVENTS", durable="api-status-consumer", manual_ack=True
    )


class Broker:
    """A consumer as the broker keeps it: where it delivers, and whether a reader is there."""

    def __init__(self, js, exists=True, others=0):
        # `others` is how many looks find another worker reading.
        self.deliver, self.others, self.exists = "inbox.other", others, exists
        self.asked, self.overtaken, self.refuse = [], False, None
        self.sub = SimpleNamespace(unsubscribe=AsyncMock(), subject="inbox.1")
        js.consumer_info, js.add_consumer = self.consumer_info, self.add_consumer
        js.subscribe_bind = AsyncMock(return_value=self.sub)

    async def consumer_info(self, stream, durable):
        if not self.exists:
            raise errors.NotFoundError
        bound = self.others > 0
        self.others -= 1
        config = ConsumerConfig(durable_name=durable, deliver_subject=self.deliver, max_deliver=5)
        return SimpleNamespace(push_bound=bound or None, config=config)

    async def add_consumer(self, stream, config):
        self.asked.append(config)
        if self.refuse:
            refuse, self.refuse = self.refuse, None
            raise refuse
        self.exists = True
        self.deliver = "inbox.late" if self.overtaken else config.deliver_subject
        self.overtaken = False


@pytest.fixture
def quiet(monkeypatch, caplog):
    import logging

    waits = []

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(telemetry_consumer.asyncio, "sleep", wait)
    caplog.set_level(logging.INFO, logger="app.services.telemetry_consumer")
    return waits


def lines(caplog):
    return [r.getMessage().split()[0] for r in caplog.records]


READ = ("telemetry.events.main.*.*", "api-telemetry-events", None, None)


@pytest.mark.asyncio
async def test_standby_waits_quietly_on_one_connection_then_reads(broker, quiet, caplog):
    import logging

    state = Broker(broker, others=3)
    await telemetry_consumer.subscribe(*READ, standby=True)
    # Three checks, none sooner than 30 seconds after the last, all on the first connection.
    assert quiet == [30, 30, 30]
    assert telemetry_consumer.nats.connect.await_count == 1
    assert lines(caplog) == ["Standing", "Reading"]
    assert all(r.levelno == logging.INFO for r in caplog.records)
    # It asked the broker who reads. It did not ask while another did, and when none did it
    # asked for delivery to a subject of its own, keeping the consumer's other settings.
    (asked,) = state.asked
    assert (asked.deliver_subject, asked.durable_name, asked.max_deliver) == ("inbox.1", READ[1], 5)
    broker.subscribe_bind.assert_awaited_once_with("DEVICE_EVENTS", asked, READ[1], manual_ack=True)
    broker.subscribe.assert_not_awaited()


@pytest.mark.asyncio
async def test_standby_creates_a_consumer_that_is_not_there(broker, quiet, caplog):
    state = Broker(broker, exists=False)
    await telemetry_consumer.subscribe(*READ, stream="TELEMETRY", max_deliver=5, standby=True)
    (asked,) = state.asked
    assert (asked.durable_name, asked.filter_subject, asked.deliver_subject, asked.max_deliver) == (
        READ[1], READ[0], "inbox.1", 5,
    )  # fmt: skip
    assert quiet == [] and lines(caplog) == ["Reading"]


@pytest.mark.asyncio
async def test_worker_refused_because_another_took_the_consumer_first_stands_by(
    broker, quiet, caplog
):
    state = Broker(broker)
    state.refuse = errors.BadRequestError(code=400, err_code=10013, description="in use")
    await telemetry_consumer.subscribe(*READ, standby=True)
    assert quiet == [30] and lines(caplog) == ["Standing", "Reading"]
    assert broker.subscribe_bind.await_count == 1


@pytest.mark.asyncio
async def test_worker_overtaken_before_it_subscribed_lets_go_and_stands_by(broker, quiet, caplog):
    state = Broker(broker)
    state.overtaken = True
    await telemetry_consumer.subscribe(*READ, standby=True)
    # The broker delivers to the other worker's subject, so this one must not stay subscribed.
    state.sub.unsubscribe.assert_awaited_once()
    assert quiet == [30] and lines(caplog) == ["Standing", "Reading"]
    assert broker.subscribe_bind.await_count == 2


@pytest.mark.asyncio
async def test_another_refusal_is_a_failure_not_a_reason_to_stand_by(broker, quiet, caplog):
    state = Broker(broker)
    state.refuse = errors.BadRequestError(code=400, err_code=10012, description="other")
    await telemetry_consumer.subscribe(*READ, standby=True)
    assert quiet == [5] and lines(caplog) == ["Reading"]


@pytest.mark.asyncio
async def test_without_standby_a_bound_consumer_is_still_an_error(broker, monkeypatch):
    bound = telemetry_consumer.nats.js.errors.Error("consumer is already bound to a subscription")
    broker.subscribe.side_effect = bound

    async def wait(seconds):
        return None

    monkeypatch.setattr(telemetry_consumer.asyncio, "sleep", wait)
    with pytest.raises(type(bound)):
        await telemetry_consumer.subscribe("device.status.>", "api-status-consumer", None, None)
    assert broker.subscribe.await_count == 6


@pytest.mark.asyncio
async def test_standby_still_gives_up_on_other_failures(broker, quiet, caplog):
    broker.consumer_info = AsyncMock(side_effect=RuntimeError("stream not found"))
    with pytest.raises(RuntimeError):
        await telemetry_consumer.subscribe("x.*", "api-x", None, None, standby=True)
    assert broker.consumer_info.await_count == 6 and not caplog.records


@pytest.mark.asyncio
async def test_reader_replaced_while_disconnected_says_so_once(broker, quiet, caplog):
    import logging

    state = Broker(broker)
    await telemetry_consumer.subscribe(*READ, standby=True)
    reconnected = telemetry_consumer.nats.connect.await_args.kwargs["reconnected_cb"]
    # Back after a short break and still the reader: nothing to say.
    await reconnected()
    assert lines(caplog) == ["Reading"]
    # Back after a break in which a standby took the consumer.
    state.deliver = "inbox.standby"
    await reconnected()
    await reconnected()
    assert lines(caplog) == ["Reading", "Replaced"]
    last = caplog.records[-1]
    assert last.levelno == logging.WARNING
    assert "api-telemetry-events" in last.getMessage() and "restart" in last.getMessage()


@pytest.mark.asyncio
async def test_reconnecting_before_reading_or_without_standby_says_nothing(broker, quiet, caplog):
    Broker(broker).deliver = "inbox.other"
    await telemetry_consumer.subscribe("device.status.>", "api-status-consumer", None, None)
    await telemetry_consumer.nats.connect.await_args.kwargs["reconnected_cb"]()
    assert lines(caplog) == []


@pytest.mark.asyncio
async def test_worker_that_cannot_confirm_it_reads_does_not_stay_subscribed(broker, quiet, caplog):
    state = Broker(broker)
    look, looks = state.consumer_info, []

    async def failing_second_look(stream, durable):
        looks.append(durable)
        if len(looks) == 2:
            raise TimeoutError("no answer from the broker")
        return await look(stream, durable)

    broker.consumer_info = failing_second_look
    await telemetry_consumer.subscribe(*READ, standby=True)
    # A subscription left behind would make the consumer look read by a worker that reads
    # nothing, and every worker, this one included, would stand by behind it.
    state.sub.unsubscribe.assert_awaited_once()
    # The failure counts as a failed attempt: retried after the short wait, then reading.
    assert quiet == [5] and lines(caplog) == ["Reading"]
    assert broker.subscribe_bind.await_count == 2
