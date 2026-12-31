"""Collector control against a dedicated empty JetStream instance."""

import asyncio
import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import nats
import pytest
from sqlalchemy import text

from app.services.collector_control import run, snapshot, start

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
BROKER = os.getenv("TEST_COLLECTOR_NATS_URL")


async def test_disabled_control(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "TOD_COLLECTOR", False)
    assert start() is None


async def seed(db, create_test_tenant, create_test_device):
    owner = await create_test_tenant(db)
    device = await create_test_device(db, owner.id, ip_address="192.0.2.4")
    for name, active, address in [
        ("main", True, "192.0.2.4"),
        ("other", True, "192.0.2.5"),
        ("main", False, "192.0.2.6"),
    ]:
        await db.execute(
            text("""INSERT INTO telemetry_bindings
          (tenant_id,device_id,collector,path,listener,protocol,address,enabled)
          VALUES (:t,:d,:name,'local','syslog','syslog',CAST(:addr AS inet),:enabled)"""),
            dict(t=owner.id, d=device.id, name=name, addr=address, enabled=active),
        )
    await db.commit()


async def test_snapshot_excludes_credentials(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    await seed(admin_session, create_test_tenant, create_test_device)
    async with service_engine.connect() as db:
        data = json.loads(await snapshot(db))
    assert set(data) == {"collector", "issued", "expires", "bindings", "limits"}
    assert data["collector"] == "main"
    assert data["limits"] == dict(
        device_rate=200, device_burst=2000, tenant_rate=1000, tenant_bytes=1048576
    )
    assert (
        datetime.fromisoformat(data["expires"]) - datetime.fromisoformat(data["issued"])
    ).total_seconds() == 60
    (row,) = data["bindings"]
    assert set(row) == set(
        "id tenant_id device_id site_id path listener protocol revision address enabled".split()
    )
    assert row["address"] == "192.0.2.4"


@pytest.mark.skipif(not BROKER, reason="requires dedicated empty test broker")
async def test_control_invalidate_heartbeat_and_ack(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    await seed(admin_session, create_test_tenant, create_test_device)
    nc = await nats.connect(BROKER)
    js = nc.jetstream()
    assert not await js.streams_info()
    sub = await nc.subscribe("telemetry.control.main")
    await nc.flush()
    tasks = [asyncio.create_task(run(service_engine, BROKER)) for _ in range(2)]

    async def control():
        return json.loads((await sub.next_msg(timeout=4)).data)

    try:
        assert len((await control())["bindings"]) == 1
        for name, size in (("RAW", 256), ("EVENTS", 512), ("FLOWS", 512)):
            config = (await js.stream_info("TELEMETRY_" + name)).config
            assert (
                config.storage == "file"
                and config.max_bytes == size << 20
                and config.max_age == 86400
            )
            assert (
                config.discard == "new"
                and config.discard_new_per_subject
                and config.max_msgs_per_subject == 1000
            )
            assert config.retention == "workqueue"
        raw = (await js.consumer_info("TELEMETRY_RAW", "raw_main")).config
        assert (
            raw.filter_subject == "telemetry.raw.main.*.*"
            and raw.deliver_subject == "telemetry.delivery.main"
        )
        assert raw.max_deliver == 5
        deliveries = await nc.subscribe("telemetry.delivery.main")
        await nc.flush()
        await js.publish("telemetry.raw.main.tenant.binding", b"receipt")
        msg = await deliveries.next_msg(timeout=2)
        assert (await js.stream_info("TELEMETRY_RAW")).state.messages == 1
        await msg.ack_sync()
        async with asyncio.timeout(2):
            while (await js.stream_info("TELEMETRY_RAW")).state.messages:
                await asyncio.sleep(0.02)
        await admin_session.execute(text("UPDATE telemetry_bindings SET enabled=false"))
        await admin_session.commit()
        assert (await control())["bindings"] == []
        boot = str(uuid4())
        data = json.dumps(dict(boot_id=boot, started=datetime.now(UTC).isoformat(), seq=1)).encode()
        for _ in range(2):
            await nc.publish("telemetry.health.main", data)
            assert await control() == dict(ack=1, boot_id=boot)
            assert (
                await admin_session.scalar(
                    text("SELECT seq FROM collector_health WHERE collector='main'")
                )
                == 1
            )
        await nc.publish("telemetry.health.main", b'{"message":"no"}')
        with pytest.raises(nats.errors.TimeoutError):
            await sub.next_msg(timeout=0.2)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await nc.close()
    async with service_engine.begin() as db:
        assert await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtext('tod.collector.main'))")
        )


async def test_snapshot_too_large_suspends_all(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    await seed(admin_session, create_test_tenant, create_test_device)
    await admin_session.execute(
        text("""INSERT INTO telemetry_bindings
        (tenant_id,device_id,collector,path,listener,protocol,address,enabled)
        SELECT tenant_id,device_id,collector,path,listener,protocol,inet '2001:db8::'+n,enabled
        FROM telemetry_bindings CROSS JOIN generate_series(1,4096)n WHERE enabled AND collector='main'""")
    )
    await admin_session.commit()
    async with service_engine.connect() as db:
        data = json.loads(await snapshot(db))
    assert data["bindings"] == []


async def test_exact_publication_grants(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    from app.collector_grants import render

    await seed(admin_session, create_test_tenant, create_test_device)
    row = (
        await admin_session.execute(
            text("SELECT tenant_id,id FROM telemetry_bindings WHERE collector='main' AND enabled")
        )
    ).one()
    async with service_engine.connect() as db:
        grants = await render(db)
    base = ["telemetry.health.main", "$JS.ACK.TELEMETRY_RAW.raw_main.>"]
    assert grants == "collector_publish = " + json.dumps(
        base + [f"telemetry.events.main.{row.tenant_id}.{row.id}"]
    )
    await admin_session.execute(text("UPDATE telemetry_bindings SET enabled=false"))
    await admin_session.commit()
    async with service_engine.connect() as db:
        assert await render(db) == "collector_publish = " + json.dumps(base)
