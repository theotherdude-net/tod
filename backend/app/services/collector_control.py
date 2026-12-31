"""Opt-in API control for the single main collector."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import nats
from nats.js import api
from sqlalchemy import text

from app.config import settings
from app.services.collector_health import decode, receive, watch

logger = logging.getLogger(__name__)
CONTROL = "telemetry.control.main"
LIMITS = {"device_rate": 200, "device_burst": 2000, "tenant_rate": 1000, "tenant_bytes": 1048576}


def start():
    if not settings.TOD_COLLECTOR:
        return None
    from app.database import engine

    return asyncio.create_task(run(engine, settings.NATS_URL))


async def snapshot(db):
    # Bound both the query result and the encoded message. Never send a partial
    # set: omitting one conflicting binding could turn ambiguity into a match.
    issued = datetime.now(UTC)
    rows = (
        await db.execute(
            text("""SELECT id,tenant_id,site_id,device_id,revision,
        path,listener,protocol,host(address) AS address,enabled
        FROM telemetry_active_bindings WHERE collector='main' ORDER BY id LIMIT 4097""")
        )
    ).mappings()
    bindings = [dict(row) for row in rows]

    def encode():
        return json.dumps(
            dict(
                collector="main",
                issued=issued.isoformat(),
                expires=(issued + timedelta(seconds=60)).isoformat(),
                bindings=bindings,
                limits=LIMITS,
            ),
            default=str,
            separators=(",", ":"),
        ).encode()

    data = encode()
    if len(bindings) > 4096 or len(data) > 900 * 1024:
        logger.error("Collector assignment exceeds snapshot limit, suspending collection")
        bindings.clear()
        return encode()
    return data


async def provision(js):
    # ACK releases the subject slot. With limits retention even healthy
    # consumers would fill each subject after 1,000 successful batches.
    for kind, size in (("raw", 256), ("events", 512), ("flows", 512)):
        await js.add_stream(
            config=api.StreamConfig(
                name="TELEMETRY_" + kind.upper(),
                subjects=[f"telemetry.{kind}.*.*.*"],
                retention=api.RetentionPolicy.WORK_QUEUE,
                storage=api.StorageType.FILE,
                max_bytes=size << 20,
                max_age=86400,
                max_msgs_per_subject=1000,
                discard=api.DiscardPolicy.NEW,
                discard_new_per_subject=True,
            )
        )
    await js.add_consumer(
        "TELEMETRY_RAW",
        config=api.ConsumerConfig(
            durable_name="raw_main",
            filter_subject="telemetry.raw.main.*.*",
            deliver_subject="telemetry.delivery.main",
            max_deliver=5,
            max_ack_pending=128,
            ack_policy=api.AckPolicy.EXPLICIT,
        ),
    )


async def _serve(engine, db, url, changed):
    async def failed(_):
        logger.warning("Collector broker connection interrupted")

    nc = await nats.connect(
        url, allow_reconnect=False, connect_timeout=3, error_cb=failed, pending_size=2 << 20
    )
    try:
        await provision(nc.jetstream())

        async def health(msg):
            try:
                report = decode(msg.data)
                await receive(engine, report, datetime.now(UTC))
                # Never publish to a caller-supplied reply subject. A replay
                # after a lost ACK receives the same confirmation.
                await nc.publish(
                    CONTROL, json.dumps(dict(ack=report.seq, boot_id=str(report.boot_id))).encode()
                )
            except ValueError:
                logger.warning("Invalid collector health metadata")
            except Exception:
                logger.warning("Collector health commit or acknowledgement failed")

        await nc.subscribe(
            "telemetry.health.main", cb=health, pending_msgs_limit=8, pending_bytes_limit=1 << 20
        )
        while nc.is_connected:
            changed.clear()
            async with db.begin():
                data = await snapshot(db)
            await nc.publish(CONTROL, data)
            try:
                await asyncio.wait_for(changed.wait(), timeout=30)
            except TimeoutError:
                pass
    finally:
        await nc.close()


async def _broker(engine, db, url, changed):
    while True:
        try:
            await _serve(engine, db, url, changed)
        except (nats.errors.Error, OSError, TimeoutError):
            logger.warning("Collector broker unavailable, retrying")
        await asyncio.sleep(5)


async def _leader(engine, db, url):
    changed = asyncio.Event()
    raw = (await db.get_raw_connection()).driver_connection
    await raw.add_listener("tod_bindings", lambda *_: changed.set())
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(_broker(engine, db, url, changed))
        while True:
            await watch(engine, datetime.now(UTC))
            await asyncio.sleep(30)
            if raw.is_closed():
                raise ConnectionError("Collector leadership lost")


async def run(engine, url):
    while True:
        try:
            async with engine.connect() as db:
                won = await db.scalar(
                    text("SELECT pg_try_advisory_lock(hashtext('tod.collector.main'))")
                )
                if won:
                    try:
                        await db.commit()
                        await _leader(engine, db, url)
                    finally:
                        # Neither the session lock nor LISTEN can return to the pool.
                        await db.invalidate()
        except Exception:
            logger.warning("Collector control interrupted, retrying")
        await asyncio.sleep(10)
