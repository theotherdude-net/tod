"""A queued batch stores and evaluates what the same readings do one at a time, in few statements."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.services import alert_evaluator, metrics_subscriber, nats_subscriber
from app.services.telemetry_consumer import process

from .test_link_health import ether, link  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TABLES = {
    "health_metrics": "time,cpu_load,free_memory,total_memory,free_disk,total_disk,temperature",
    "interface_metrics": "time,interface,rx_bytes,tx_bytes",
    "interface_health": "time,interface,oper_up,link_downs,uptime_s",
    "wireless_metrics": "time,interface,client_count,avg_signal,ccq,frequency",
    "flow_interfaces": "if_index,name,since",
}


def message(kind, device, at, subject=None, **fields):
    body = dict(type=kind, device_id=str(device.id), tenant_id=str(device.tenant_id),
                collected_at=at.isoformat(), **fields)  # fmt: skip
    return SimpleNamespace(
        subject=subject or f"device.metrics.{kind}.{device.id}",
        data=json.dumps(body).encode(),
        ack=AsyncMock(),
        nak=AsyncMock(),
    )


def health(device, at, cpu, free=50):
    return message("health", device, at, health=dict(
        cpu_load=str(cpu), free_memory=str(free), total_memory="100",
        free_disk="10", total_disk="40", temperature=""))  # fmt: skip


def interfaces(device, at, downs=0, name="ether1"):
    return message("interfaces", device, at, uptime="1h",
                   interfaces=[dict(ether(name, link_downs=downs, oper_up=True), index=1),
                               dict(ether("ether2", link_downs=0, oper_up=True), index=2)])  # fmt: skip


def wireless(device, at, clients):
    return message("wireless", device, at, wireless=[
        dict(interface="wifi1", client_count=clients, avg_signal=-60, ccq=90, frequency=5180)])  # fmt: skip


@pytest.fixture
def ingest(link, service_engine):  # noqa: F811
    factory = async_sessionmaker(service_engine, expire_on_commit=False)

    async def run(events, module=metrics_subscriber):
        await process(events, factory, module._write, module._write_many)

    return dict(link, run=run, engine=service_engine)


async def contents(s, device):
    found = {}
    for table, columns in TABLES.items():
        rows = await s["db"].execute(
            text(f"SELECT {columns} FROM {table} WHERE device_id=:d ORDER BY 1,2"),
            dict(d=device.id),
        )
        found[table] = [tuple(r) for r in rows]
    row = await s["db"].execute(
        text("SELECT last_cpu_load,last_memory_used_pct FROM devices WHERE id=:d"),
        dict(d=device.id),
    )
    found["device"] = tuple(row.one())
    await s["db"].commit()
    return found


def readings(device, now):
    """Three polls, so that one device appears several times in one batch."""
    out = []
    for n, minutes in enumerate((3, 2, 1)):
        at = now - timedelta(minutes=minutes)
        out += [health(device, at, 10 + n, 50 - n), interfaces(device, at, n, f"uplink{n}"),
                wireless(device, at, n)]  # fmt: skip
    return out


async def test_batch_stores_what_single_messages_store(ingest):
    s = ingest
    together, alone = readings(s["device"], s["now"]), readings(s["theirs"], s["now"])
    await s["run"](together)
    for msg in alone:
        await s["run"]([msg])
    for msg in together + alone:
        msg.ack.assert_awaited_once()
    batch, single = await contents(s, s["device"]), await contents(s, s["theirs"])
    assert batch == single
    assert batch["device"] == (12, 52)
    assert [len(batch[t]) for t in ("health_metrics", "interface_metrics", "wireless_metrics")] == [3, 6, 3]  # fmt: skip


async def test_bad_reading_does_not_take_its_neighbors(ingest):
    s = ingest
    now = s["now"]
    good, bad = health(s["device"], now, 20), health(s["theirs"], now, 99_999)  # over smallint
    unknown = message("mystery", s["theirs"], now)
    await s["run"]([bad, good, unknown])
    assert [m.ack.await_count for m in (bad, good, unknown)] == [0, 1, 0]
    assert [m.nak.await_count for m in (bad, good, unknown)] == [1, 0, 1]
    assert len((await contents(s, s["device"]))["health_metrics"]) == 1
    assert (await contents(s, s["theirs"]))["health_metrics"] == []


async def test_batch_alerts_like_single_messages(ingest):
    s = ingest
    await s["rule"]("cpu_load", "gt", 90)
    now = s["now"]
    # Two polls of one device over the limit in one batch open one alert, not two.
    await s["run"]([health(s["device"], now - timedelta(minutes=1), 95), health(s["device"], now, 96),
                    health(s["theirs"], now, 97)])  # fmt: skip
    assert await s["alerts"]() == [("firing", "warning", "cpu_load", 95.0)]
    assert await s["alerts"](s["theirs"]) == []  # the other organization has no such rule
    await s["run"]([health(s["device"], now, 5), health(s["theirs"], now, 5)])
    still = await s["db"].scalar(
        text("SELECT count(*) FROM alert_events WHERE device_id=:d AND status='firing' AND resolved_at IS NULL"),
        dict(d=s["device"].id),
    )  # fmt: skip
    await s["db"].commit()
    assert still == 0


async def test_statements_do_not_grow_with_the_batch(ingest, create_test_device):
    s = ingest
    await s["rule"]("cpu_load", "gt", 90)
    devices = [await create_test_device(s["db"], s["owner"].id) for _ in range(12)]
    await s["db"].commit()
    sent = []

    @sa_event.listens_for(s["engine"].sync_engine, "before_cursor_execute")
    def count(conn, cursor, statement, *_):
        sent.append(statement)

    async def cost(some, minute):
        await s["run"]([health(d, s["now"] - timedelta(minutes=minute), 5) for d in some])
        sent.clear()
        await s["run"]([health(d, s["now"], 6) for d in some])
        return len(sent)

    assert await cost(devices[:2], 5) == await cost(devices, 4) <= 4


async def test_status_batch_looks_up_open_alerts_once(ingest, monkeypatch):
    s = ingest
    now = s["now"]
    looked = []
    real = alert_evaluator._has_open_alert

    async def has_open(device_id, *args, **kwargs):
        looked.append(device_id)
        return await real(device_id, *args, **kwargs)

    monkeypatch.setattr(alert_evaluator, "_has_open_alert", has_open)

    def status(device, state):
        msg = message("x", device, now, subject=f"device.status.{device.id}")
        msg.data = json.dumps(dict(device_id=str(device.id), tenant_id=str(device.tenant_id),
                                   status=state, last_seen=now.isoformat())).encode()  # fmt: skip
        return msg

    async def run(*events):
        await s["run"](list(events), nats_subscriber)

    # Nothing is open for either: no further question is asked.
    await run(status(s["device"], "online"), status(s["theirs"], "online"))
    assert looked == []
    # An outage and its end in one batch still close the alert the outage opened.
    monkeypatch.setattr(alert_evaluator.settings, "GROUP_OFFLINE_NOTIFICATIONS", False)
    await run(status(s["device"], "offline"), status(s["device"], "online"))
    await run(status(s["theirs"], "offline"), status(s["device"], "online"))
    await run(status(s["theirs"], "online"), status(s["device"], "online"))
    for device in (s["device"], s["theirs"]):
        rows = await s["db"].execute(
            text("SELECT status,resolved_at IS NULL FROM alert_events WHERE device_id=:d AND metric='offline'"),
            dict(d=device.id),
        )  # fmt: skip
        found = [tuple(r) for r in rows]
        assert found and not any(state == "firing" and still for state, still in found)
    await s["db"].commit()


@pytest.mark.parametrize("kind", ["status", "metrics"])
async def test_storing_a_poll_does_not_wait_for_a_log_or_flow_being_stored(ingest, kind):
    """A row that refers to a device holds a light lock on it until its commit.

    Waiting for that lock, with several devices on each side, is how the two deadlock.
    """
    s = ingest
    devices, now = (s["device"], s["theirs"]), s["now"]
    if kind == "metrics":
        module, events = metrics_subscriber, [health(d, now, 5) for d in devices]
    else:
        module, events = nats_subscriber, []
        for d in devices:
            msg = message("x", d, now, subject=f"device.status.{d.id}")
            msg.data = json.dumps(dict(device_id=str(d.id), tenant_id=str(d.tenant_id),
                                       status="online", last_seen=now.isoformat())).encode()  # fmt: skip
            events.append(msg)
    async with s["engine"].connect() as storing, s["engine"].connect() as db:
        for d in devices:
            await storing.execute(
                text("SELECT 1 FROM devices WHERE id=:d FOR KEY SHARE"), dict(d=d.id)
            )
        await db.execute(text("SET lock_timeout='500ms'"))
        await module._write_many(db, events)
        await db.rollback()


async def test_unchanged_links_are_checked_together_and_lost_rows_come_back(ingest):
    s, now = ingest, ingest["now"]
    devices, sent = (s["device"], s["theirs"]), []

    async def rows(device):
        return len((await contents(s, device))["interface_health"])

    await s["run"]([interfaces(d, now - timedelta(minutes=3)) for d in devices])
    assert [await rows(d) for d in devices] == [2, 2]

    @sa_event.listens_for(s["engine"].sync_engine, "before_cursor_execute")
    def count(conn, cursor, statement, *_):
        sent.append(statement)

    await s["run"]([interfaces(d, now - timedelta(minutes=2)) for d in devices])
    assert [await rows(d) for d in devices] == [2, 2]
    assert not any("INSERT INTO interface_health" in q for q in sent)
    # One device's rows are gone, as when a transaction failed after the memory was written.
    await s["db"].execute(
        text("DELETE FROM interface_health WHERE device_id=:d"), dict(d=devices[0].id)
    )
    await s["db"].commit()
    await s["run"]([interfaces(d, now - timedelta(minutes=1)) for d in devices])
    assert [await rows(d) for d in devices] == [2, 2]
