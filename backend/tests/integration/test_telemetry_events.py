"""Typed events reach PostgreSQL only under the assignment that is current at commit."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.services.telemetry_consumer import process
from app.services.telemetry_events import DELIVERIES, write, write_many

from .test_agent_telemetry import enroll

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
GAPS = text("""SELECT tenant_id,device_id,stream,dropped_samples,reason
    FROM ingest_gaps WHERE kind='consumer_drop' ORDER BY started_at""")


@pytest_asyncio.fixture
async def source(admin_session, service_engine, create_test_tenant, create_test_device):
    """An active agent assignment and a way to deliver collector batches for it."""
    db = admin_session
    row = await enroll(db, create_test_tenant, create_test_device)
    await db.execute(text("UPDATE remote_agents SET inventory_site_id=:site WHERE id=:agent"), row)
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='consumer_drop'"))
    await db.commit()
    factory = async_sessionmaker(service_engine, expire_on_commit=False)
    at = datetime.now(UTC) - timedelta(hours=1)

    def message(n=2, delivered=1, subject=None, data=None, **change):
        rows = [
            dict(
                dict(
                    id=str(uuid4()),
                    tenant_id=str(row["tenant"]),
                    binding_id=str(row["binding"]),
                    binding_revision=1,
                    site_id=str(row["site"]),
                    device_id=str(row["device"]),
                    source="syslog",
                    source_address=row["address"],
                    match="agent",
                    received_at=(at + timedelta(seconds=i)).isoformat(),
                    body=dict(message=f"fixture {i}", severity=6, program="system,info"),
                ),
                **change,
            )
            for i in range(n)
        ]
        return SimpleNamespace(
            subject=subject or f"telemetry.events.main.{row['tenant']}.{row['binding']}",
            data=data or json.dumps(rows).encode(),
            metadata=SimpleNamespace(num_delivered=delivered),
            ack=AsyncMock(),
            nak=AsyncMock(),
        )

    async def deliver(*messages):
        await process(list(messages), factory, write, write_many)

    async def count():
        return await db.scalar(
            text("SELECT count(*) FROM telemetry_events WHERE tenant_id=:tenant"), row
        )

    yield SimpleNamespace(row=row, db=db, message=message, deliver=deliver, count=count)
    await db.rollback()
    await db.execute(text("DELETE FROM telemetry_events WHERE tenant_id=:tenant"), row)
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='consumer_drop'"))
    await db.commit()


async def test_redelivery_inserts_once(source, app_session_factory, create_test_tenant):
    s = source
    msg = s.message()
    await s.deliver(msg)
    await s.deliver(msg)
    assert msg.ack.await_count == 2 and not msg.nak.called
    stored = (
        await s.db.execute(
            text("""SELECT count(*),sum(pg_column_size(e)),min(match),min(collector),
                min(host(source_address)),min(binding_revision)
            FROM telemetry_events e WHERE tenant_id=:tenant AND device_id=:device
              AND site_id=:site AND binding_id=:binding"""),
            s.row,
        )
    ).one()
    assert stored[0] == 2 and stored[2:] == ("agent", "main", s.row["address"], 1)
    # Usage counts each stored row once, with the size retention will subtract.
    assert (
        await s.db.execute(
            text("SELECT source,rows,bytes FROM telemetry_usage WHERE tenant_id=:tenant"), s.row
        )
    ).all() == [("syslog", 2, stored[1])]
    other = await create_test_tenant(s.db)
    await s.db.commit()
    for tenant, seen in ((s.row["tenant"], 2), (other.id, 0)):
        async with app_session_factory(str(tenant)) as scoped:
            assert await scoped.scalar(text("SELECT count(*) FROM telemetry_events")) == seen
    assert not (await s.db.execute(GAPS)).all()


async def test_revoked_binding_with_queued_events(source):
    s = source
    await s.db.execute(text("UPDATE remote_agents SET revoked_at=now() WHERE id=:agent"), s.row)
    await s.db.commit()
    msg = s.message(3)
    await s.deliver(msg)
    msg.ack.assert_awaited_once()
    assert await s.count() == 0
    # The assignment no longer proves ownership, so the loss is not relabeled.
    assert (await s.db.execute(GAPS)).all() == [(None, None, "syslog", 3, "stale")]


async def test_deleted_device(source):
    s = source
    await s.db.execute(text("DELETE FROM devices WHERE id=:device"), s.row)
    await s.db.commit()
    msg = s.message()
    await s.deliver(msg)
    msg.ack.assert_awaited_once()
    assert await s.count() == 0
    assert (await s.db.execute(GAPS)).all() == [(None, None, "syslog", 2, "stale")]


async def test_concurrent_reassignment(source):
    s = source
    # An uncommitted revision change holds the assignment. The writer must wait
    # for it and then judge the batch against the committed result.
    await s.db.execute(
        text("UPDATE telemetry_bindings SET revision=revision+1 WHERE id=:binding"), s.row
    )
    msg = s.message()
    pending = asyncio.create_task(s.deliver(msg))
    await asyncio.sleep(0.5)
    assert not pending.done()
    await s.db.commit()
    await asyncio.wait_for(pending, 10)
    msg.ack.assert_awaited_once()
    assert await s.count() == 0
    assert (await s.db.execute(GAPS)).all() == [(None, None, "syslog", 2, "stale")]
    # The reverse order: a writer that holds the assignment delays the change.
    current = s.message(binding_revision=2)
    await s.deliver(current)
    assert await s.count() == 2


@pytest.mark.parametrize(
    "change",
    [
        dict(site_id=str(uuid4())),
        dict(site_id=None),
        dict(device_id=str(uuid4())),
        dict(source_address="192.0.2.99"),
        dict(match="vpn"),
        dict(source="trap"),
        dict(binding_revision=7),
    ],
)
async def test_record_that_disagrees_with_the_assignment_is_discarded(source, change):
    s = source
    msg = s.message(**change)
    await s.deliver(msg)
    msg.ack.assert_awaited_once()
    assert await s.count() == 0
    assert [g[3:] for g in (await s.db.execute(GAPS)).all()] == [(2, "stale")]


async def test_subject_tenant_mismatch_rejected(source, create_test_tenant):
    s = source
    other = await create_test_tenant(s.db)
    await s.db.commit()
    forged = f"telemetry.events.main.{other.id}.{s.row['binding']}"
    good = s.message()
    early = s.message(subject=forged)
    # A bad neighbor neither stores anything nor holds back a valid batch.
    await s.deliver(early, good)
    early.nak.assert_awaited_once()
    assert not early.ack.called
    good.ack.assert_awaited_once()
    assert await s.count() == 2
    assert not (await s.db.execute(GAPS)).all()
    for tenant in (other.id,):
        assert not await s.db.scalar(
            text("SELECT count(*) FROM telemetry_events WHERE tenant_id=:t"), dict(t=tenant)
        )


async def test_poison_batch_ends_with_gap(source):
    s = source
    for delivered in range(1, DELIVERIES):
        msg = s.message(5, delivered=delivered, tenant_id=str(uuid4()))
        await s.deliver(msg)
        msg.nak.assert_awaited_once()
    assert not (await s.db.execute(GAPS)).all()
    last = s.message(5, delivered=DELIVERIES, tenant_id=str(uuid4()))
    unreadable = s.message(delivered=DELIVERIES, data=b"\xff not json")
    # A row the table refuses is also final. NUL cannot be stored as text.
    refused = s.message(1, delivered=DELIVERIES, body=dict(message="a\u0000b"))
    await s.deliver(last, unreadable, refused)
    for msg in (last, unreadable, refused):
        msg.ack.assert_awaited_once()
        assert not msg.nak.called
    assert await s.count() == 0
    # The binding and revision still identify the owner. Unreadable data does not.
    assert sorted((await s.db.execute(GAPS)).all(), key=lambda g: (g[3], g[2] or "")) == [
        (None, None, None, 1, "invalid"),
        (s.row["tenant"], s.row["device"], "syslog", 1, "invalid"),
        (s.row["tenant"], s.row["device"], "syslog", 5, "invalid"),
    ]


async def test_broker_delivery_stores_once_and_ends_poison(source, service_engine):
    """The real consumer: bounded redelivery, acknowledgment and an empty stream."""
    import nats

    from app.config import settings
    from app.services.collector_control import provision
    from app.services.telemetry_consumer import stop, subscribe

    s = source
    nc = await nats.connect(settings.NATS_URL)
    js = nc.jetstream()
    await provision(js)
    consumer = None
    try:
        good, poison = s.message(), s.message(4, tenant_id=str(uuid4()))
        for msg in (poison, good):
            await js.publish(msg.subject, msg.data)
        consumer = await subscribe(
            "telemetry.events.main.*.*",
            "api-telemetry-events",
            async_sessionmaker(service_engine, expire_on_commit=False),
            write,
            stream="TELEMETRY_EVENTS",
            max_deliver=DELIVERIES,
        )
        async with asyncio.timeout(20):
            while (await js.stream_info("TELEMETRY_EVENTS")).state.messages:
                await asyncio.sleep(0.05)
        info = await js.consumer_info("TELEMETRY_EVENTS", "api-telemetry-events")
        assert info.config.max_deliver == DELIVERIES and info.num_ack_pending == 0
        assert await s.count() == 2
        assert (await s.db.execute(GAPS)).all() == [
            (s.row["tenant"], s.row["device"], "syslog", 4, "invalid")
        ]
    finally:
        if consumer:
            await stop(consumer)
        for name in ("RAW", "EVENTS", "FLOWS"):
            await js.delete_stream("TELEMETRY_" + name)
        await nc.close()


@pytest.mark.parametrize("several", [2, 12])
async def test_queued_batches_take_the_same_few_statements(
    source, service_engine, create_test_device, several
):
    """One assignment that ended among them loses only its own records."""
    from sqlalchemy import event

    s, sent = source, []
    revoked = await create_test_device(s.db, s.row["tenant"])
    gone = uuid4()
    await s.db.commit()
    messages = [s.message(3) for _ in range(several)]
    late = s.message(
        4,
        subject=f"telemetry.events.main.{s.row['tenant']}.{gone}",
        binding_id=str(gone),
        device_id=str(revoked.id),
    )

    @event.listens_for(service_engine.sync_engine, "before_cursor_execute")
    def count(conn, cursor, statement, *_):
        sent.append(statement)

    await s.deliver(*messages, late)
    # Lock, read the assignments, store, and one line for the loss.
    assert len(sent) == 4
    for msg in (*messages, late):
        msg.ack.assert_awaited_once()
    assert await s.count() == 3 * several
    usage = await s.db.execute(
        text("SELECT rows FROM telemetry_usage WHERE tenant_id=:tenant"), s.row
    )
    assert usage.scalars().all() == [3 * several]
    assert (await s.db.execute(GAPS)).all() == [(None, None, "syslog", 4, "stale")]
