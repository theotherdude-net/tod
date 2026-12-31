"""Whether readings are stored as fast as pollers send them, and when some were discarded.

The broker holds readings until they are stored. When storage falls too far behind, it
discards the oldest to make room. Nothing else in TOD can tell that they existed.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

from nats.js.errors import NotFoundError

logger = logging.getLogger(__name__)

NAME = "Stored readings"
# The durable consumers whose stream discards its oldest messages, and what each stores.
WATCHED = {
    ("DEVICE_EVENTS", "api-metrics-consumer"): "health and traffic readings",
    ("DEVICE_EVENTS", "api-status-consumer"): "online and offline changes",
    ("DEVICE_EVENTS", "api-interface-consumer"): "interface details",
    ("WIRELESS_REGISTRATIONS", "api-wireless-reg-consumer"): "Wi-Fi client readings",
}
LATE = timedelta(minutes=2)
RECENT = timedelta(hours=1)  # a loss keeps the check failing this long
REMEMBER = timedelta(hours=24)
KEY = "queue:discarded"


async def look(js, now) -> dict[str, tuple[timedelta, bool]]:
    """For each kind of reading: the age of the oldest one waiting, and whether any is lost.

    The broker moves a slow consumer past what it discards and does not report it. So look
    where the oldest unread message is. In a stream that has begun to discard, the messages
    at the front go next, and an unread one there means those before it went unread too. A
    consumer that keeps up has its unread messages at the other end.
    """
    found = {}
    for stream in sorted({stream for stream, _ in WATCHED}):
        try:
            state = (await js.stream_info(stream)).state
            consumers = {c.name: c for c in await js.consumers_info(stream)}
        except NotFoundError:
            continue  # no poller has reported yet
        for (owner, durable), kind in WATCHED.items():
            c = consumers.get(durable)
            if owner != stream or c is None:
                continue
            late, lost = timedelta(), False
            if c.num_pending or c.num_ack_pending:
                start = max(state.first_seq, c.ack_floor.stream_seq + 1)
                try:
                    oldest = await js.get_msg(
                        stream, start, subject=c.config.filter_subject, next=True
                    )
                    late = max(late, now - oldest.time)
                    ahead = oldest.seq - state.first_seq
                    lost = state.first_seq > 1 and ahead <= state.messages // 100
                except NotFoundError:
                    pass  # stored since
            found[kind] = (late, lost)
    return found


async def _remember(redis, kinds, now) -> dict[str, tuple[datetime, datetime]]:
    """When each kind was last being discarded, from and to. A new loss an hour later starts over."""
    saved = json.loads(await redis.get(KEY) or "{}")
    spans = {k: tuple(map(datetime.fromisoformat, v)) for k, v in saved.items()}
    spans = {k: v for k, v in spans.items() if now - v[1] < REMEMBER}
    for kind in kinds:
        first, last = spans.get(kind, (now, now))
        spans[kind] = (first if now - last < RECENT else now, now)
    if kinds:
        value = json.dumps({k: [t.isoformat() for t in v] for k, v in spans.items()})
        await redis.set(KEY, value, ex=int(REMEMBER.total_seconds()))
    return spans


def describe(found, spans, now) -> dict:
    """The System Health line."""
    parts, ok = [], True
    for kind, (late, lost) in found.items():
        if lost:
            ok = False
            parts.append(
                f"The server cannot keep up. It is discarding {kind} before they are stored, "
                "so graphs have gaps and alerts can be missed"
            )
        elif late >= LATE:
            ok = False
            minutes = int(late.total_seconds() // 60)
            parts.append(f"The server is behind. It is storing {kind} {minutes} minutes late")
    for kind, (first, last) in sorted(spans.items()):
        if found.get(kind, (None, False))[1]:
            continue
        ok = ok and now - last >= RECENT
        parts.append(
            f"Some {kind} were discarded between {first:%Y-%m-%d %H:%M} and "
            f"{last:%Y-%m-%d %H:%M} UTC and are missing from graphs"
        )
    return {"name": NAME, "ok": ok, "detail": ". ".join(parts) or "Stored as they arrive"}


async def stored_readings(now=None) -> dict:
    from app.services import alert_evaluator, event_publisher

    now = now or datetime.now(UTC)
    try:
        async with asyncio.timeout(6):
            js = (await event_publisher._get_nats()).jetstream()
            found = await look(js, now)
    except Exception:
        return {"name": NAME, "ok": False, "detail": "Could not check whether readings are stored"}
    lost = [kind for kind, (_, lost) in found.items() if lost]
    if lost:
        logger.warning("Readings discarded before they were stored: %s", ", ".join(lost))
    try:
        spans = await _remember(await alert_evaluator._get_redis(), lost, now)
    except Exception:
        spans = {}  # what is happening now is still said
    return describe(found, spans, now)


async def watch():
    """Look once a minute, so that a loss nobody was looking at is remembered."""
    while True:
        try:
            await stored_readings()
        except Exception:
            logger.warning("Could not check whether readings are stored")
        await asyncio.sleep(60)
