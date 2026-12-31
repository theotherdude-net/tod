"""Bounded, in-order ingestion for the poller's durable JetStream consumers."""

import asyncio
import logging
from contextlib import suppress

import nats
from nats.js.api import ConsumerConfig
from nats.js.errors import BadRequestError, NotFoundError

from app.config import settings

logger = logging.getLogger(__name__)


async def process(messages, session_factory, write, write_many=None):
    """Commit queued events together. Run side effects and ACK only after success.

    `write_many` stores several messages with fewer statements than `write` for each, and
    gives the same result and one callback for each message. It takes a consistent order of
    its own when it locks devices.
    """
    committing = False
    try:
        async with session_factory() as session:
            # Health and status both lock device rows. Take them in a consistent
            # order across streams, preserving per-device order and ACK order.
            callbacks = [None] * len(messages)
            queued = sorted(
                enumerate(messages),
                key=lambda item: item[1].subject.rsplit(".", 1)[-1] if len(messages) > 1 else "",
            )
            if write_many and len(messages) > 1:
                done = await write_many(session, [msg for _, msg in queued])
                for (i, _), callback in zip(queued, done, strict=True):
                    callbacks[i] = callback
            else:
                for i, msg in queued:
                    callbacks[i] = await write(session, msg)
            committing = True
            await session.commit()
    except Exception:
        # The session has rolled back. Isolate invalid data without replaying an
        # uncertain commit or discarding valid neighboring events.
        if not committing and len(messages) > 1:
            mid = len(messages) // 2
            await process(messages[:mid], session_factory, write, write_many)
            await process(messages[mid:], session_factory, write, write_many)
            return
        logger.exception("Telemetry transaction failed on %s", messages[0].subject)
        for msg in messages:
            with suppress(Exception):
                await msg.nak()
        return

    for msg, callback in zip(messages, callbacks):
        try:
            if callback:
                await callback()
            await msg.ack()
        except Exception:
            logger.exception("Telemetry completion failed on %s", msg.subject)
            with suppress(Exception):
                await msg.nak()


def split(messages, lanes):
    """Divide messages into parts of about 32, at most `lanes`, each with every message of
    its devices.

    A device's messages stay together and in order. The devices with most messages are
    placed first, each in the shortest part so far.
    """
    devices = {}
    for msg in messages:
        devices.setdefault(msg.subject.rsplit(".", 1)[-1], []).append(msg)
    parts = [[] for _ in range(min(lanes, len(devices), -(-len(messages) // 32)))]
    for queued in sorted(devices.values(), key=len, reverse=True):
        min(parts, key=len).extend(queued)
    return parts


class TelemetryConsumer:
    """Reads one durable consumer, at most 32 messages for each lane at a time.

    With `lanes` above one, different devices are handled at the same time, each lane in its
    own transaction and holding one database connection. The next messages are taken when
    every lane is done, so one device is never handled twice at once.

    With `gather` it waits that many seconds after a first message for others to join it. A
    transaction costs as much for one message as for thirty.
    """

    def __init__(
        self, nc, subscription, session_factory, write, write_many=None, lanes=1, gather=0
    ):
        self.nc = nc
        self.subscription = subscription
        self.session_factory = session_factory
        self.write = write
        self.write_many = write_many
        self.lanes = lanes
        self.gather = gather
        self.stopping = False
        self.task = asyncio.create_task(self._run())

    async def _run(self):
        while not self.stopping:
            try:
                first = await self.subscription.next_msg(timeout=1)
            except nats.errors.TimeoutError:
                continue
            except Exception:
                logger.exception("Telemetry subscription interrupted")
                await asyncio.sleep(1)
                continue
            messages, room = [first], 32 * self.lanes - 1
            if self.gather and self.subscription.pending_msgs < room and not self.stopping:
                await asyncio.sleep(self.gather)
            for _ in range(min(room, self.subscription.pending_msgs)):
                try:
                    messages.append(await self.subscription.next_msg(timeout=1))
                except Exception:
                    break
            parts = [messages] if self.lanes == 1 else split(messages, self.lanes)
            await asyncio.gather(
                *(process(p, self.session_factory, self.write, self.write_many) for p in parts)
            )

    async def close(self):
        self.stopping = True
        try:
            async with asyncio.timeout(20):
                await self.task
                await self.nc.flush()
        finally:
            # Unread deliveries remain unacknowledged for the durable consumer.
            await self.nc.close()


# How long a standby waits before it looks again at a consumer another worker reads.
STANDBY = 30
# The broker's refusal to move a consumer that has a reader to another subscription.
TAKEN = 10013


async def take(nc, js, subject, stream, durable, max_deliver):
    """Become the one reader of a durable consumer. Return None while another worker reads it.

    The broker delivers a consumer's messages to one subject and refuses to change that
    subject while a reader is subscribed to it. Each worker asks for delivery to a subject of
    its own. Two workers that start together therefore cannot both be sent messages, and a
    reader that was replaced while its connection was down is sent nothing when it returns.
    """
    try:
        info = await js.consumer_info(stream, durable)
    except NotFoundError:
        info = None
    if info and info.push_bound:
        return None
    config = (
        info.config
        if info
        else ConsumerConfig(durable_name=durable, filter_subject=subject, max_deliver=max_deliver)
    )
    config.deliver_subject = nc.new_inbox()
    try:
        await js.add_consumer(stream, config=config)
    except BadRequestError as e:
        if e.err_code != TAKEN:
            raise
        return None
    sub = await js.subscribe_bind(stream, config, durable, manual_ack=True)
    # Another worker may have asked between this one's request and its subscription.
    # The broker delivers to whoever asked last, so only that worker reads.
    try:
        now = (await js.consumer_info(stream, durable)).config.deliver_subject
    except BaseException:
        # A subscription left behind would look like a reader to every worker, this one too.
        with suppress(Exception):
            await sub.unsubscribe()
        raise
    if now != config.deliver_subject:
        await sub.unsubscribe()
        return None
    return sub


async def subscribe(
    subject,
    durable,
    session_factory,
    write,
    stream="DEVICE_EVENTS",
    max_deliver=None,
    standby=False,
    write_many=None,
    lanes=1,
    gather=0,
):
    """Bind the durable consumer and read it, `lanes` devices at a time.

    One subscription reads a consumer, which keeps each subject in order. With
    `standby` a worker that finds the consumer taken waits on this one connection
    and reads when the reader is gone. Without it, a taken consumer is an error.
    """
    mine = {}

    async def reconnected():
        # A standby can take the consumer only while its reader is disconnected. A reader
        # that returns to find delivery moved is sent nothing more, so it says so once.
        if not mine:
            return
        try:
            now = (await js.consumer_info(stream, durable)).config.deliver_subject
        except Exception:
            return
        if mine and now != mine["subject"]:
            mine.clear()
            logger.warning(
                "Replaced as reader of %s (%s) while disconnected. Another worker reads it now. "
                "This worker reads nothing from it and will not stand by until it restarts.",
                stream,
                durable,
            )

    nc = await nats.connect(
        settings.NATS_URL,
        max_reconnect_attempts=-1,
        reconnect_time_wait=2,
        reconnected_cb=reconnected,
    )
    try:
        js = nc.jetstream()
        attempt, waiting = 0, False
        while True:
            try:
                if standby:
                    sub = await take(nc, js, subject, stream, durable, max_deliver)
                    if sub is None:
                        if not waiting:
                            logger.info(
                                "Standing by for %s: another worker reads %s", stream, durable
                            )
                        attempt, waiting = 0, True
                        await asyncio.sleep(STANDBY)
                        continue
                    logger.info("Reading %s as %s", stream, durable)
                    mine["subject"] = sub.subject
                else:
                    # Only a caller that asks for a delivery limit gets a consumer config.
                    extra = (
                        {"config": ConsumerConfig(max_deliver=max_deliver)} if max_deliver else {}
                    )
                    sub = await js.subscribe(
                        subject, stream=stream, durable=durable, manual_ack=True, **extra
                    )
                return TelemetryConsumer(nc, sub, session_factory, write, write_many, lanes, gather)
            except Exception:
                attempt += 1
                if attempt == 6:
                    raise
                await asyncio.sleep(5)
    except BaseException:
        await nc.close()
        raise


async def stop(consumer):
    if consumer is not None:
        try:
            await consumer.close()
        except Exception:
            logger.exception("Error stopping telemetry subscription")
