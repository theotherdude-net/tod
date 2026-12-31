"""Flow minutes reach PostgreSQL only under the assignment that is current at commit."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.collector_grants import render
from app.services.collector_health import decode, receive
from app.services.flows import DELIVERIES, write, write_many
from app.services.telemetry_consumer import process
from app.services.telemetry_retention import sweep

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
GAPS = text("""SELECT tenant_id,device_id,stream,dropped_samples,reason
    FROM ingest_gaps WHERE kind='consumer_drop' ORDER BY started_at""")
MINUTE = (datetime.now(UTC) - timedelta(minutes=5)).replace(second=0, microsecond=0)


async def exporter(db, create_test_tenant, create_test_device, listener="netflow"):
    address = "192.0.2.21"
    """An organization with one device assigned to the NetFlow listener."""
    tenant = await create_test_tenant(db)
    device = await create_test_device(db, tenant.id, ip_address=address)
    row = dict(tenant=tenant.id, device=device.id, address=address, binding=uuid4())
    await db.execute(
        text("""INSERT INTO telemetry_bindings
            (id,tenant_id,device_id,collector,path,listener,protocol,address,enabled)
            VALUES(:binding,:tenant,:device,'main','local',:listener,'flow',CAST(:address AS inet),true)"""),
        dict(row, listener=listener),
    )
    return row


def message(row, n=2, delivered=1, subject=None, minute=MINUTE, exporter=None, **change):
    rows = [
        dict(
            in_if=1,
            out_if=2,
            src="198.51.100.7",
            dst=f"203.0.113.{i + 1}",
            proto=6,
            service_port=443,
            app="https",
            app_source="port",
            bytes=1000 + i,
            packets=10,
            bytes_estimated=None,
            time_estimated=False,
        )
        for i in range(n)
    ]
    body = dict(
        id=str(uuid4()),
        seq=0,
        tenant_id=str(row["tenant"]),
        binding_id=str(row["binding"]),
        binding_revision=1,
        site_id=None,
        device_id=str(row["device"]),
        minute=minute.isoformat(),
        rows=rows,
        exporter=exporter,
    )
    body.update(change)
    return SimpleNamespace(
        subject=subject or f"telemetry.flows.main.{row['tenant']}.{row['binding']}",
        data=json.dumps(body).encode(),
        metadata=SimpleNamespace(num_delivered=delivered),
        ack=AsyncMock(),
        nak=AsyncMock(),
    )


def report(seen, **change):
    return dict(
        dict(
            version="netflow9",
            rate=None,
            rate_source="",
            last_seen=seen.isoformat(),
            missing_packets=0,
            missing_flows=0,
            awaiting_template=0,
            unusable=0,
            datagrams=1,
        ),
        **change,
    )


@pytest_asyncio.fixture
async def flows(admin_session, service_engine, create_test_tenant, create_test_device):
    db = admin_session
    a = await exporter(db, create_test_tenant, create_test_device)
    # The second organization's device has the same address and reports the same
    # hosts. One listener never serves one address for two organizations.
    b = await exporter(db, create_test_tenant, create_test_device, "sflow")
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='consumer_drop'"))
    await db.commit()
    factory = async_sessionmaker(service_engine, expire_on_commit=False)

    async def deliver(*messages):
        await process(list(messages), factory, write, write_many)

    async def total(row):
        return (
            await db.execute(
                text(
                    "SELECT count(*),coalesce(sum(bytes),0) FROM flow_minutes WHERE tenant_id=:tenant"
                ),
                row,
            )
        ).one()

    yield SimpleNamespace(a=a, b=b, db=db, deliver=deliver, total=total, factory=factory)
    await db.rollback()
    for row in (a, b):
        await db.execute(text("DELETE FROM flow_minutes WHERE tenant_id=:tenant"), row)
        await db.execute(text("DELETE FROM telemetry_usage WHERE tenant_id=:tenant"), row)
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='consumer_drop'"))
    await db.commit()


async def test_flows_isolation(flows, app_session_factory):
    f = flows
    await f.deliver(message(f.a, 2), message(f.b, 3))
    assert tuple(await f.total(f.a)) == (2, 2001) and tuple(await f.total(f.b)) == (3, 3003)
    for row, seen in ((f.a, 2), (f.b, 3)):
        async with app_session_factory(str(row["tenant"])) as scoped:
            assert await scoped.scalar(text("SELECT count(*) FROM flow_minutes")) == seen
            assert (
                await scoped.scalar(text("SELECT count(DISTINCT device_id) FROM flow_minutes")) == 1
            )
    # One organization's subject cannot carry another's assignment or rows.
    forged = message(f.a, subject=f"telemetry.flows.main.{f.b['tenant']}.{f.a['binding']}")
    crossed = message(f.b, binding_id=str(f.a["binding"]))
    await f.deliver(forged, crossed)
    forged.nak.assert_awaited_once()
    crossed.nak.assert_awaited_once()
    assert tuple(await f.total(f.a)) == (2, 2001) and tuple(await f.total(f.b)) == (3, 3003)
    # The broker grant names the exact subject of each flow assignment.
    grants = await render(f.db)
    for row in (f.a, f.b):
        assert f'"telemetry.flows.main.{row["tenant"]}.{row["binding"]}"' in grants
        assert f"telemetry.events.main.{row['tenant']}" not in grants
    # Deleting a device removes its flows and leaves the other organization's.
    await f.deliver(message(f.a, 0, exporter=report(MINUTE)))
    await f.db.execute(text("DELETE FROM devices WHERE id=:device"), f.a)
    await f.db.commit()
    assert tuple(await f.total(f.a)) == (0, 0) and tuple(await f.total(f.b)) == (3, 3003)
    assert not await f.db.scalar(
        text("SELECT count(*) FROM flow_exporters WHERE tenant_id=:tenant"), f.a
    )


async def test_late_batch_adds_once_and_redelivery_adds_nothing(flows):
    f = flows
    first = message(f.a, 2)
    await f.deliver(first)
    await f.deliver(first)
    assert first.ack.await_count == 2 and tuple(await f.total(f.a)) == (2, 2001)
    usage = text("SELECT source,rows FROM telemetry_usage WHERE tenant_id=:tenant")
    assert (await f.db.execute(usage, f.a)).all() == [("flow", 2)]
    size = await f.db.scalar(
        text("SELECT bytes/rows FROM telemetry_usage WHERE tenant_id=:tenant"), f.a
    )
    print(f"stored bytes per flow row: {size}")
    assert size < 200
    # More traffic for a minute that was already stored arrives as another batch.
    await f.deliver(message(f.a, 2))
    assert tuple(await f.total(f.a)) == (4, 4002)
    assert (await f.db.execute(usage, f.a)).all() == [("flow", 4)]
    # A large minute is split. Each part stores its own rows under the same batch.
    part = message(f.a, 1, seq=256)
    await f.deliver(part)
    assert tuple(await f.total(f.a))[0] == 5
    assert not (await f.db.execute(GAPS)).all()


async def test_rows_without_addresses_and_estimates_are_kept_apart(flows):
    f = flows
    msg = message(f.a, 3)
    body = json.loads(msg.data)
    body["rows"][0].update(src=None, dst=None)
    body["rows"][1].update(bytes_estimated=0, time_estimated=True)
    body["rows"][2].update(bytes_estimated=10020)
    msg.data = json.dumps(body).encode()
    await f.deliver(msg)
    stored = (
        await f.db.execute(
            text("""SELECT host(src),bytes_estimated,time_estimated FROM flow_minutes
                WHERE tenant_id=:tenant ORDER BY seq"""),
            f.a,
        )
    ).all()
    # No estimate is not an estimate of zero.
    assert [tuple(r) for r in stored] == [
        (None, None, False),
        ("198.51.100.7", 0, True),
        ("198.51.100.7", 10020, False),
    ]


async def test_exporter_counts(flows):
    f = flows
    seen = MINUTE + timedelta(seconds=30)
    first = message(f.a, 0, exporter=report(seen, missing_flows=4, awaiting_template=2))
    await f.deliver(first)
    await f.deliver(first)
    state = text("""SELECT minute,version,rate,rate_source,missing_packets,missing_flows,
        awaiting_template,datagrams,last_seen FROM flow_exporters
        WHERE tenant_id=:tenant AND device_id=:device ORDER BY minute""")
    assert [tuple(r) for r in (await f.db.execute(state, f.a)).all()] == [
        (MINUTE, "netflow9", None, "", 0, 4, 2, 1, seen)
    ]
    # A second report inside the same minute adds to it. A redelivery adds nothing.
    again = message(
        f.a,
        0,
        exporter=report(seen + timedelta(seconds=20), missing_flows=1, rate_source="unsampled"),
    )
    await f.deliver(again)
    await f.deliver(again)
    # An older report that arrives afterwards changes nothing.
    await f.deliver(message(f.a, 0, exporter=report(seen - timedelta(seconds=9), missing_flows=50)))
    # The next minute has its own counts, so a reply can state the loss in its window.
    later = MINUTE + timedelta(minutes=1)
    await f.deliver(
        message(f.a, 0, minute=later, exporter=report(later, rate=10.0, rate_source="exporter"))
    )
    assert [tuple(r) for r in (await f.db.execute(state, f.a)).all()] == [
        (MINUTE, "netflow9", None, "unsampled", 0, 5, 2, 2, seen + timedelta(seconds=20)),
        (later, "netflow9", 10.0, "exporter", 0, 0, 0, 1, later),
    ]
    assert not await f.db.scalar(
        text("SELECT count(*) FROM flow_exporters WHERE tenant_id=:tenant"), f.b
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(binding_revision=7),
        dict(device_id=str(uuid4())),
        dict(site_id=str(uuid4())),
    ],
)
async def test_batch_that_disagrees_with_the_assignment_is_discarded(flows, change):
    f = flows
    msg = message(f.a, 2, **change)
    await f.deliver(msg)
    msg.ack.assert_awaited_once()
    assert tuple(await f.total(f.a)) == (0, 0)
    assert [g[2:] for g in (await f.db.execute(GAPS)).all()] == [("flow", 2, "stale")]


async def test_disabled_assignment_stores_nothing(flows):
    f = flows
    await f.db.execute(text("UPDATE telemetry_bindings SET enabled=false WHERE id=:binding"), f.a)
    await f.db.commit()
    msg = message(f.a, 3)
    await f.deliver(msg)
    assert tuple(await f.total(f.a)) == (0, 0)
    assert (await f.db.execute(GAPS)).all() == [(None, None, "flow", 3, "stale")]


def oversized(row):
    return message(row, 257)


@pytest.mark.parametrize(
    "build",
    [
        oversized,
        lambda row: message(row, minute=MINUTE + timedelta(seconds=1)),
        lambda row: message(row, minute=MINUTE - timedelta(days=2)),
        lambda row: message(row, minute=MINUTE + timedelta(hours=1)),
        lambda row: message(row, seq=1001),
        lambda row: message(row, surprise=1),
        lambda row: message(row, 1, rows=[dict(bytes=-1)]),
    ],
)
async def test_flows_bounds(flows, build):
    f = flows
    for delivered in range(1, DELIVERIES):
        msg = build(f.a)
        msg.metadata.num_delivered = delivered
        await f.deliver(msg)
        msg.nak.assert_awaited_once()
    last = build(f.a)
    last.metadata.num_delivered = DELIVERIES
    await f.deliver(last)
    last.ack.assert_awaited_once()
    assert tuple(await f.total(f.a)) == (0, 0)
    assert [g[2] for g in (await f.db.execute(GAPS)).all()] == ["flow"]
    assert [g[4] for g in (await f.db.execute(GAPS)).all()] == ["invalid"]


async def test_flows_retention(flows, service_engine):
    f = flows
    now = datetime.now(UTC)
    # Stored 3 days ago, as the consumer would have then.
    old = (now - timedelta(days=3)).replace(second=0, microsecond=0)
    for row in (f.a, f.b):
        await f.db.execute(
            text("""INSERT INTO flow_minutes(minute,batch_id,seq,tenant_id,device_id,binding_id,
                binding_revision,in_if,out_if,proto,service_port,bytes,packets)
                VALUES(:old,gen_random_uuid(),0,:tenant,:device,:binding,1,1,2,6,443,500,5)"""),
            dict(row, old=old),
        )
        await f.db.execute(
            text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
                VALUES(:tenant,'flow',:day,1,100)"""),
            dict(row, day=old.date()),
        )
        await f.db.execute(
            text("""INSERT INTO flow_exporters(tenant_id,device_id,minute,version,last_seen)
                VALUES(:tenant,:device,:old,'ipfix',:old)"""),
            dict(row, old=old),
        )
    await f.db.execute(
        text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:tenant,'flow',2)"), f.a
    )
    await f.db.commit()
    await f.deliver(message(f.a, 2), message(f.b, 2))
    async with service_engine.connect() as connection:
        removed = await sweep(connection, now)
    assert [(d.tenant_id, d.source, d.rows, d.reason) for d in removed] == [
        (f.a["tenant"], "flow", 1, "expired")
    ]
    # The other organization keeps its default 30 days.
    assert tuple(await f.total(f.a)) == (2, 2001) and tuple(await f.total(f.b)) == (3, 2501)
    heard = text("SELECT count(*) FROM flow_exporters WHERE tenant_id=:tenant")
    assert await f.db.scalar(heard, f.a) == 0 and await f.db.scalar(heard, f.b) == 1
    await f.db.execute(text("DELETE FROM telemetry_retention WHERE tenant_id=:tenant"), f.a)
    await f.db.commit()


async def test_flows_over_the_storage_limit_are_evicted_and_the_loss_is_recorded(
    flows, service_engine
):
    f = flows
    now = datetime.now(UTC)
    old = (now - timedelta(days=3)).replace(second=0, microsecond=0)
    for row in (f.a, f.b):
        await f.db.execute(
            text("""INSERT INTO flow_minutes(minute,batch_id,seq,tenant_id,device_id,binding_id,
                binding_revision,in_if,out_if,proto,service_port,bytes,packets)
                VALUES(:old,gen_random_uuid(),0,:tenant,:device,:binding,1,1,2,6,443,500,5)"""),
            dict(row, old=old),
        )
        await f.db.execute(
            text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
                VALUES(:tenant,'flow',:day,1,100)"""),
            dict(row, day=old.date()),
        )
    await f.db.execute(
        text("""INSERT INTO telemetry_retention(tenant_id,source,days,max_bytes)
            VALUES(:tenant,'flow',30,50)"""),
        f.a,
    )
    await f.db.commit()
    async with service_engine.connect() as connection:
        removed = await sweep(connection, now)
    assert [(d.tenant_id, d.source, d.rows, d.reason) for d in removed] == [
        (f.a["tenant"], "flow", 1, "storage_limit")
    ]
    kept = text("SELECT count(*) FROM flow_minutes WHERE tenant_id=:tenant")
    assert await f.db.scalar(kept, f.a) == 0 and await f.db.scalar(kept, f.b) == 1
    gap = await f.db.execute(
        text("""SELECT tenant_id,stream,dropped_samples,reason FROM ingest_gaps
            WHERE kind='storage_limit'"""),
    )
    assert gap.all() == [(f.a["tenant"], "flow", 1, "Storage limit reached")]
    await f.db.execute(text("DELETE FROM telemetry_retention WHERE tenant_id=:tenant"), f.a)
    await f.db.execute(text("DELETE FROM ingest_gaps WHERE kind='storage_limit'"))
    await f.db.commit()


async def test_collector_reports_which_limit_took_the_detail(flows, service_engine):
    f = flows
    now = datetime.now(UTC)
    drops = [
        dict(binding_id=str(f.a["binding"]), revision=1, source="flow", reason=reason, count=n)
        for reason, n in (("key_share", 7), ("key_table", 2))
    ]
    body = dict(boot_id=str(uuid4()), started=now.isoformat(), seq=1, drops=drops)
    assert await receive(service_engine, decode(json.dumps(body).encode()), now)
    found = await f.db.execute(
        text("""SELECT tenant_id,device_id,stream,dropped_samples,reason FROM ingest_gaps
            WHERE kind='collector_drop' AND tenant_id=:tenant ORDER BY reason"""),
        f.a,
    )
    assert [tuple(r) for r in found.all()] == [
        (f.a["tenant"], f.a["device"], "flow", 7, "key_share"),
        (f.a["tenant"], f.a["device"], "flow", 2, "key_table"),
    ]
    await f.db.execute(text("DELETE FROM ingest_gaps WHERE tenant_id=:tenant"), f.a)
    await f.db.commit()


async def test_queued_minutes_of_two_organizations_go_in_together(flows, service_engine):
    from sqlalchemy import event

    f, sent = flows, []
    seen = MINUTE + timedelta(seconds=30)
    later = MINUTE + timedelta(minutes=1)
    queued = [
        message(f.a, 3, exporter=report(seen, datagrams=2)),
        message(f.b, 2, exporter=report(seen)),
        message(f.a, 1, seq=3),
        message(f.a, 2, minute=later, exporter=report(later)),
        message(f.b, 5, binding_revision=9),  # an assignment that has changed since
    ]

    @event.listens_for(service_engine.sync_engine, "before_cursor_execute")
    def count(conn, cursor, statement, *_):
        sent.append(statement)

    await f.deliver(*queued)
    # Lock, read the assignments, rows, exporters, and one line for the loss.
    assert len(sent) == 5
    for msg in queued:
        msg.ack.assert_awaited_once()
    assert tuple(await f.total(f.a)) == (6, 1000 + 1001 + 1002 + 1000 + 1000 + 1001)
    assert tuple(await f.total(f.b)) == (2, 2001)
    numbered = await f.db.execute(
        text("SELECT seq FROM flow_minutes WHERE tenant_id=:tenant ORDER BY minute,seq"), f.a
    )
    assert sorted(numbered.scalars()) == [0, 0, 1, 1, 2, 3]
    assert [g[2:] for g in (await f.db.execute(GAPS)).all()] == [("flow", 5, "stale")]
    # The same messages again change nothing.
    await f.deliver(*queued[:4])
    assert (await f.total(f.a))[0] == 6 and (await f.total(f.b))[0] == 2


@pytest.mark.parametrize("n", [4, 5])
async def test_retention_resumes_inside_a_busy_minute(flows, service_engine, monkeypatch, n):
    from app.services import telemetry_retention as retention

    f = flows
    old = MINUTE - timedelta(days=31)
    await f.db.execute(
        text("""INSERT INTO flow_minutes(minute,batch_id,seq,tenant_id,device_id,binding_id,
            binding_revision,in_if,out_if,proto,service_port,bytes,packets)
            SELECT :old,gen_random_uuid(),n,:tenant,:device,:binding,1,1,2,6,443,500,5
            FROM generate_series(1,CAST(:n AS integer)) n"""),
        dict(f.a, old=old, n=n),
    )
    await f.db.execute(
        text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
            VALUES(:tenant,'flow',:day,:n,1000)"""),
        dict(f.a, day=old.date(), n=n),
    )
    await f.db.execute(
        text("""INSERT INTO flow_exporters(tenant_id, device_id, minute, version, last_seen)
                VALUES (:tenant,:device,:old,'ipfix',:old)"""),
        dict(f.a, old=old),
    )
    await f.db.commit()
    monkeypatch.setattr(retention, "BATCH", 2)
    progress = retention.Progress()
    async with service_engine.connect() as conn:
        assert sum(r.rows for r in await sweep(conn, MINUTE, progress, seconds=0)) == 2
        assert sum(r.rows for r in await sweep(conn, MINUTE, progress)) == n - 2
    assert not await f.db.scalar(
        text("SELECT count(*) FROM flow_minutes WHERE tenant_id=:tenant"), f.a
    )
    assert not await f.db.scalar(
        text("SELECT count(*) FROM flow_exporters WHERE tenant_id=:tenant"), f.a
    )
