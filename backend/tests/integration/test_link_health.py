"""Link health through the real tables: storage, organization scope, events and alerts."""

import asyncio
import importlib.util
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.routers import alerts as alerts_router
from app.routers import link_health as link_health_router
from app.services import (
    alert_evaluator,
    api_key_service,
    link_health,
    maintenance,
    metrics_subscriber,
)
from app.services.link_health import Measure

from .test_telemetry_events_api import INSERT as INSERT_EVENT
from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
REAL_DISPATCH = alert_evaluator._dispatch_async
WHO = text("SELECT current_user")


class Counters:
    """The breach counters the evaluator keeps in Redis, held in memory."""

    def __init__(self):
        self.counts, self.sets = {}, {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def delete(self, *keys):
        for key in keys:
            self.counts.pop(key, None)

    async def zadd(self, key, members):
        self.sets.setdefault(key, {}).update(members)

    async def zremrangebyscore(self, key, low, high):
        self.sets[key] = {m: v for m, v in self.sets.get(key, {}).items() if v > high}

    async def zcard(self, key):
        return len(self.sets.get(key, {}))

    async def get(self, key):
        return self.counts.get(key)

    async def set(self, key, value, ex=None):
        self.counts[key] = value

    async def eval(self, script, keys, key, was, becomes, expiry):
        """The one script link health uses: replace a value only if it is what was read."""
        assert script is link_health._SWAP and keys == 1
        if (self.counts.get(key) or "") != was:
            return 0
        self.counts[key] = becomes
        return 1

    expire = AsyncMock()


@pytest_asyncio.fixture
async def link(admin_session, admin_engine, service_engine, create_test_tenant, create_test_device, monkeypatch):  # fmt: skip
    for module in (alert_evaluator, link_health, maintenance):
        _bind_session_factory(monkeypatch, module, admin_engine)
    published, dispatched = AsyncMock(), AsyncMock()
    monkeypatch.setattr(alert_evaluator, "publish_event", published)
    monkeypatch.setattr(alert_evaluator, "_dispatch_async", dispatched)
    memory = Counters()
    monkeypatch.setattr(alert_evaluator, "_get_redis", AsyncMock(return_value=memory))
    alert_evaluator._rule_cache.clear()
    db = admin_session
    owner, other = await create_test_tenant(db), await create_test_tenant(db)
    # Both organizations have a device at the same address with the same interface names.
    device = await create_test_device(db, owner.id, ip_address="192.0.2.21")
    theirs = await create_test_device(db, other.id, ip_address="192.0.2.21")
    await db.commit()
    now = datetime.now(UTC).replace(microsecond=0)
    # Storing and reading use the service login, as in production, never the owner's.
    service = AsyncSession(service_engine, expire_on_commit=False)

    last = {}

    async def polled(minutes_ago, interfaces, dev=device, tenant=owner, **extra):
        last[dev.id] = interfaces
        assert await service.scalar(WHO) == "tod_service"
        await metrics_subscriber._insert_interface_metrics(
            service,
            dict(
                device_id=str(dev.id),
                tenant_id=str(tenant.id),
                collected_at=(now - timedelta(minutes=minutes_ago)).isoformat(),
                interfaces=interfaces,
                **extra,
            ),
        )
        await service.commit()

    async def emptied():
        """As if the readings so far had left the window: no rows, and none remembered."""
        await db.execute(text("DELETE FROM interface_health"))
        await db.execute(text("DELETE FROM interface_metrics"))
        await db.commit()
        for key in [k for k in memory.counts if k.startswith("link:kept:")]:
            del memory.counts[key]

    async def event(seconds_ago, message, source="syslog", dev=device, tenant=owner, **attributes):
        await db.execute(
            INSERT_EVENT,
            dict(
                at=now - timedelta(seconds=seconds_ago), id=uuid.uuid4(), tenant=tenant.id,
                site=None, device=dev.id, source=source, match="bound", time_text=None,
                severity=6, facility=3, program="interface,info", message=message,
                attributes=json.dumps(attributes),
            ),
        )  # fmt: skip
        await db.commit()

    async def current(dev=device, tenant=owner):
        assert await service.scalar(WHO) == "tod_service"
        found = await link_health.current(service, str(tenant.id), str(dev.id), now)
        await service.rollback()
        return found

    async def rule(metric, operator, threshold, tenant=owner, enabled=True):
        made = await db.scalar(
            text("""INSERT INTO alert_rules
                (tenant_id,name,metric,operator,threshold,duration_polls,severity,enabled,is_default)
                VALUES(:t,:m,:m,:o,:v,1,'warning',:e,true) RETURNING id"""),
            dict(t=tenant.id, m=metric, o=operator, v=threshold, e=enabled),
        )
        await db.commit()
        alert_evaluator._rule_cache.clear()
        return made

    async def evaluate(dev=device, tenant=owner):
        # The evaluator is given the message that was just stored, as the subscriber does.
        await alert_evaluator.evaluate(
            str(dev.id), str(tenant.id), "interfaces", {"interfaces": last.get(dev.id, [])}
        )

    async def alerts(dev=device):
        rows = await db.execute(
            text("""SELECT status,severity,metric,value FROM alert_events
                WHERE device_id=:d ORDER BY fired_at,status"""),
            dict(d=dev.id),
        )
        await db.commit()
        return [(r.status, r.severity, r.metric, float(r.value)) for r in rows]

    yield dict(
        db=db, owner=owner, other=other, device=device, theirs=theirs, now=now, polled=polled,
        event=event, current=current, rule=rule, evaluate=evaluate, alerts=alerts, emptied=emptied,
        memory=memory,
        published=published, dispatched=dispatched, service=service,
    )  # fmt: skip
    await service.rollback()
    await service.close()


def ether(name="ether1", **readings):
    return dict(name=name, rx_bytes=1, tx_bytes=2, running=True, type="ether", **readings)


async def stored(s, dev=None):
    rows = await s["db"].execute(
        text("""SELECT interface,oper_up,speed_mbps,rx_errors,tx_errors,fcs_errors,
            rx_drops,tx_drops,link_downs,rx_packets,tx_packets,uptime_s
            FROM interface_health WHERE device_id=:d ORDER BY time,interface"""),
        dict(d=(dev or s["device"]).id),
    )
    await s["db"].commit()
    return [tuple(r) for r in rows]


async def counters(s):
    """Rows of traffic counters for the test's own device. Other tests leave theirs in the table."""
    count = text("SELECT count(*) FROM interface_metrics WHERE device_id = :d")
    return await s["db"].scalar(count, dict(d=s["device"].id))


async def test_a_poll_stores_its_readings_and_leaves_missing_ones_empty(link):
    s = link
    # An older poller sends counters only: no health row, and its counters are still stored.
    await s["polled"](3, [ether(), ether("ether2", index=2)])
    assert await stored(s) == []
    assert await counters(s) == 2
    await s["polled"](
        2,
        [
            ether(oper_up=True, speed_mbps=1000, rx_errors=3, tx_errors=0, fcs_errors=1,
                  rx_drops=4, tx_drops=5, link_downs=6, rx_packets=7, tx_packets=8),
            ether("ether2", oper_up=False, link_downs="many", rx_errors=-1),
            ether("bridge1"),
        ],
        uptime="1h1m1s",
    )  # fmt: skip
    assert await stored(s) == [
        ("ether1", True, 1000, 3, 0, 1, 4, 5, 6, 7, 8, 3661),
        ("ether2", False, None, None, None, None, None, None, None, None, None, 3661),
    ]
    assert await counters(s) == 5


async def test_one_organizations_samples_never_produce_anothers_finding(
    link, app_session_factory, monkeypatch
):
    s = link
    for i, downs in enumerate([0, 1, 2, 3]):
        await s["polled"](4 - i, [ether(link_downs=downs, rx_errors=i)])
        await s["polled"](4 - i, [ether(link_downs=0, rx_errors=0)], s["theirs"], s["other"])
    for seconds in (200, 140, 80):
        await s["event"](seconds, "ether9 link down", dev=s["theirs"], tenant=s["other"])
    assert await s["current"]() == [
        Measure("errors_rising", "ether1", 3),
        Measure("flapping", "ether1", 3),
    ]
    assert await s["current"](s["theirs"], s["other"]) == [
        Measure("errors_rising", "ether1", 0),
        Measure("flapping", "ether1", 0),
        Measure("flapping", "ether9", 3),
    ]
    # A device asked for under the wrong organization has nothing.
    assert await s["current"](s["device"], s["other"]) == []
    assert await s["current"](s["theirs"], s["owner"]) == []
    # It is the organization in the query that keeps them apart: the same read with that
    # one condition taken out does return the other organization's samples.
    unscoped = str(link_health._SAMPLES).replace(
        "tenant_id = CAST(:tenant AS uuid)", "CAST(:tenant AS uuid) IS NOT NULL"
    )
    assert unscoped != str(link_health._SAMPLES)
    scoped = link_health._SAMPLES
    monkeypatch.setattr(link_health, "_SAMPLES", text(unscoped))
    assert await s["current"](s["device"], s["other"]) != []
    monkeypatch.setattr(link_health, "_SAMPLES", scoped)
    assert await s["current"](s["device"], s["other"]) == []
    # Row-level security shows each organization its own rows only.
    for tenant, device in ((s["owner"], s["device"]), (s["other"], s["theirs"])):
        async with app_session_factory(str(tenant.id)) as session:
            seen = await session.execute(text("SELECT DISTINCT device_id FROM interface_health"))
            assert [r[0] for r in seen] == [device.id]
    async with app_session_factory() as session:
        assert (await session.execute(text("SELECT * FROM interface_health"))).all() == []


async def test_polls_that_repeat_the_last_one_store_no_row_and_read_as_unchanged(link):
    s = link
    steady = [ether(oper_up=True, rx_errors=7, link_downs=2, rx_packets=10), ether("ether2")]
    for minutes_ago in range(12, 2, -1):
        # Packets move on every poll. They are not a reason to store a row.
        steady[0]["rx_packets"] += 1000
        await s["polled"](minutes_ago, steady, uptime=f"{60 - minutes_ago}m")
    # Ten polls: ten rows of traffic counters for each interface, one row of link health.
    assert await counters(s) == 20
    assert await stored(s) == [
        ("ether1", True, None, 7, None, None, None, None, 2, 1010, None, 2880)
    ]
    # Read back, every poll is there and nothing moved: known zeros, not unknowns.
    assert await s["current"]() == [
        Measure("errors_rising", "ether1", 0),
        Measure("flapping", "ether1", 0),
    ]
    # A link-down between two polls is stored with the packets and uptime of that poll.
    moved = [dict(steady[0], link_downs=3, rx_packets=99_000), steady[1]]
    await s["polled"](2, moved, uptime="58m")
    await s["polled"](1, moved, uptime="59m")
    assert await stored(s) == [
        ("ether1", True, None, 7, None, None, None, None, 2, 1010, None, 2880),
        ("ether1", True, None, 7, None, None, None, None, 3, 99_000, None, 3480),
    ]
    assert await s["current"]() == [
        Measure("errors_rising", "ether1", 0),
        Measure("flapping", "ether1", 1),
    ]
    # The other organization's device has the same name and address and is stored on its own.
    await s["polled"](1, moved, s["theirs"], s["other"])
    assert len(await stored(s, s["theirs"])) == 1


async def test_a_restart_between_two_stored_rows_is_not_counted_as_link_downs(link):
    s = link
    await s["polled"](10, [ether(link_downs=1)], uptime="2m")
    for minutes_ago in range(9, 0, -1):
        # Nothing moved, so these polls store no row, whatever the uptime was.
        await s["polled"](minutes_ago, [ether(link_downs=1)])
    # The counter is past its old value and so is the uptime, but the device has been up
    # for less time than has passed since the last stored row.
    await s["polled"](0, [ether(link_downs=4)], uptime="5m")
    assert len(await stored(s)) == 2
    assert await s["current"]() == [Measure("flapping", "ether1", 0)]


async def readings(s, column="oper_up", name="ether1"):
    """What each poll of the last minutes reads for one interface, oldest first, by minutes ago."""
    samples, cut_from = await link_health._read_samples(
        s["service"], str(s["owner"].id), str(s["device"].id), s["now"]
    )
    assert cut_from is None
    await s["service"].rollback()
    return {
        int((s["now"] - x["time"]).total_seconds() // 60): x[column]
        for x in sorted(samples, key=lambda x: x["time"])
        if x["interface"] == name and x["time"] >= s["now"] - link_health.WINDOW
    }


async def test_a_change_while_the_memory_was_away_is_stored_when_it_comes_back(link, monkeypatch):
    s = link
    up, down = [ether(oper_up=True)], [ether(oper_up=False)]
    await s["polled"](5, up)
    await s["polled"](4, up)
    # The memory cannot be reached while the link goes down.
    reach = alert_evaluator._get_redis
    monkeypatch.setattr(alert_evaluator, "_get_redis", AsyncMock(side_effect=OSError("down")))
    await s["polled"](3, down)
    # It is back and still says "up" was stored last. The link is up again.
    monkeypatch.setattr(alert_evaluator, "_get_redis", reach)
    await s["polled"](2, up)
    await s["polled"](1, up)
    await s["polled"](0, up)
    assert await readings(s) == {5: True, 4: True, 3: False, 2: True, 1: True, 0: True}
    # A row too many while the two disagreed, never one too few, and then it is quiet.
    assert [r[1] for r in await stored(s)] == [True, False, True, True]
    # The memory emptied under it: the next poll is stored whole, nothing is lost.
    s["memory"].counts.clear()
    await s["polled"](0, down)
    assert (await readings(s))[0] is False


async def test_a_poll_stored_after_a_later_one_leaves_every_poll_reading_what_it_read(link):
    s = link
    up = [ether(oper_up=True, link_downs=1), ether("ether2", oper_up=True)]
    await s["polled"](6, up, uptime="1h")
    await s["polled"](3, up, uptime="1h3m")
    await s["polled"](2, up, uptime="1h4m")
    # Delivered late: the poll of four minutes ago, in which ether1 was down.
    down = [ether(oper_up=False, link_downs=2), up[1]]
    await s["polled"](4, down, uptime="1h2m")
    # The polls after it had read ether1 as its older row. They still do.
    assert await readings(s) == {6: True, 4: False, 3: True, 2: True}
    assert await readings(s, name="ether2") == {6: True, 4: True, 3: True, 2: True}
    # The row put back says nothing about packets or uptime: they were not kept for that poll.
    put_back = [r for r in await stored(s) if r[0] == "ether1"][-1]
    assert put_back == ("ether1", True, None, None, None, None, None, None, 1, None, None, None)
    # The next poll is stored whole and the one after stores nothing.
    before = len(await stored(s))
    await s["polled"](1, up, uptime="1h5m")
    await s["polled"](0, up, uptime="1h6m")
    assert len(await stored(s)) == before + 2
    assert await readings(s) == {6: True, 4: False, 3: True, 2: True, 1: True, 0: True}


async def test_two_workers_storing_polls_of_one_device_at_once_lose_no_reading(
    link, service_engine, create_test_device, monkeypatch
):
    """With the real Redis and two database sessions, in whatever order they happen to run."""
    from redis.asyncio import Redis

    from app.config import settings

    s = link
    async with Redis.from_url(settings.REDIS_URL, decode_responses=True) as redis:
        monkeypatch.setattr(alert_evaluator, "_get_redis", AsyncMock(return_value=redis))
        # The script as Redis runs it: replaces what was read, refuses anything else, and expires.
        key = f"link:kept:test-{uuid.uuid4()}"
        assert await redis.eval(link_health._SWAP, 1, key, "", "one", 60) == 1
        assert await redis.eval(link_health._SWAP, 1, key, "", "two", 60) == 0
        assert await redis.eval(link_health._SWAP, 1, key, "one", "two", 60) == 1
        assert await redis.get(key) == "two" and 0 < await redis.ttl(key) <= 60
        await redis.delete(key)

        async def poll(session, device, minutes_ago, up):
            await metrics_subscriber._insert_interface_metrics(
                session,
                dict(
                    device_id=str(device.id),
                    tenant_id=str(s["owner"].id),
                    collected_at=(s["now"] - timedelta(minutes=minutes_ago)).isoformat(),
                    interfaces=[ether(oper_up=up), ether("ether2", oper_up=True)],
                ),
            )
            await session.commit()

        one = AsyncSession(service_engine, expire_on_commit=False)
        two = AsyncSession(service_engine, expire_on_commit=False)
        devices = []
        try:
            for trial in range(12):
                device = await create_test_device(
                    s["db"], s["owner"].id, ip_address=f"192.0.2.{100 + trial}"
                )
                await s["db"].commit()
                devices.append(device)
                after = bool(trial % 2)
                await poll(one, device, 5, True)
                # The link goes down and comes back in two polls that are stored at once.
                await asyncio.gather(poll(one, device, 4, False), poll(two, device, 3, True))
                await poll(one, device, 2, after)
                samples, _ = await link_health._read_samples(
                    one, str(s["owner"].id), str(device.id), s["now"]
                )
                await one.rollback()
                read = {
                    int((s["now"] - x["time"]).total_seconds() // 60): x["oper_up"]
                    for x in samples
                    if x["interface"] == "ether1"
                }
                assert read == {5: True, 4: False, 3: True, 2: after}, trial
        finally:
            await one.close()
            await two.close()
            for device in devices:
                await redis.delete(f"link:kept:{s['owner'].id}:{device.id}")


async def test_a_trap_and_a_log_line_for_one_link_down_count_once(link):
    s = link
    # The poll links interface number 3 to ether2 before the events arrive.
    await s["polled"](14, [ether("ether2", index=3, oper_up=True)])
    trap = dict(trap_oid=link_health.LINK_DOWN_TRAP, if_index="3", if_oper_status="2")
    for seconds in (600, 400, 200):
        await s["event"](seconds, "link down", source="trap", **trap)
        await s["event"](seconds - 1, "ether2 link down")
    # Other traps and log lines are not link-downs.
    await s["event"](100, "link up", source="trap", trap_oid="1.3.6.1.6.3.1.1.5.4", if_index="3")
    await s["event"](99, "ether2 link up")
    assert await s["current"]() == [Measure("flapping", "ether2", 3)]
    # A number that no poll has named still pairs with the log line beside it.
    await s["event"](50, "link down", source="trap", trap_oid=link_health.LINK_DOWN_TRAP, if_index="77")  # fmt: skip
    await s["event"](49, "ether7 link down")
    assert await s["current"]() == [
        Measure("flapping", "ether2", 3),
        Measure("flapping", "ether7", 1),
    ]


async def test_speed_is_compared_with_the_median_of_the_previous_day(link):
    s = link
    for hours in (30, 20, 10, 5):
        await s["polled"](hours * 60, [ether(speed_mbps=10 if hours == 30 else 1000, oper_up=True)])
    await s["polled"](1, [ether(speed_mbps=100, oper_up=True)])
    await s["polled"](1, [ether(speed_mbps=10, oper_up=True)], s["theirs"], s["other"])
    assert await s["current"]() == [Measure("speed_drop", "ether1", 90.0)]
    # One reading and no history: the speed is known but a drop is not.
    assert await s["current"](s["theirs"], s["other"]) == []


async def test_the_usual_speed_is_the_one_held_longest_not_the_one_stored_most_often(link):
    s = link
    # A gigabit link for a day, stored once an hour because nothing moved.
    for hours in range(23, 0, -1):
        await s["polled"](hours * 60, [ether(speed_mbps=1000, oper_up=True)])
    # Half an hour of renegotiating, a row a minute: more rows than the day before it.
    for minutes_ago in range(50, 20, -1):
        await s["polled"](minutes_ago, [ether(speed_mbps=100 if minutes_ago % 2 else 10, oper_up=True)])  # fmt: skip
    await s["polled"](20, [ether(speed_mbps=1000, oper_up=True)])
    await s["polled"](1, [ether(speed_mbps=100, oper_up=True)])
    rows = [r[2] for r in await stored(s)]
    assert rows.count(1000) == 24 and len(rows) == 55
    # By rows the middle speed would be 100 and there would be no drop to report.
    assert sorted(rows[:-1])[len(rows[:-1]) // 2] == 100
    assert await s["current"]() == [Measure("speed_drop", "ether1", 90.0)]


async def test_a_finding_opens_a_warning_without_notification_and_resolves(link):
    s = link
    await s["rule"]("link_flapping", "gte", 3)
    await s["rule"]("link_flapping", "gte", 3, tenant=s["other"])
    for i, downs in enumerate([0, 1, 2, 3]):
        await s["polled"](4 - i, [ether(link_downs=downs)])
        await s["polled"](4 - i, [ether(link_downs=0)], s["theirs"], s["other"])
    await s["evaluate"]()
    await s["evaluate"](s["theirs"], s["other"])
    assert await s["alerts"]() == [("firing", "warning", "link_flapping", 3.0)]
    assert await s["alerts"](s["theirs"]) == []
    # No channel is linked to a default rule, so nothing is sent.
    s["dispatched"].assert_not_called()
    assert s["published"].await_count == 1
    # A second poll in the same state does not open a second alert.
    await s["evaluate"]()
    assert len(await s["alerts"]()) == 1
    # The link-downs leave the window: the alert resolves.
    await s["emptied"]()
    await s["polled"](1, [ether(link_downs=3)])
    await s["polled"](0, [ether(link_downs=3)])
    await s["evaluate"]()
    assert [a[0] for a in await s["alerts"]()] == ["resolved", "resolved"]
    # Evaluated once more so the alert could resolve, then nothing: no further alert rows.
    for _ in range(2):
        await s["evaluate"]()
    assert [a[0] for a in await s["alerts"]()] == ["resolved", "resolved"]


async def test_a_disabled_rule_and_a_device_without_readings_open_nothing(link):
    s = link
    await s["rule"]("link_flapping", "gte", 3, enabled=False)
    await s["rule"]("link_errors_rising", "gte", 3)
    for i in range(4):
        await s["polled"](4 - i, [ether(link_downs=i)])
    await s["evaluate"]()
    # Flapping is turned off, and nothing is known about errors: unknown is not "no errors".
    assert await s["alerts"]() == []


async def test_readings_a_device_stops_stating_neither_open_nor_resolve_an_alert(link, monkeypatch):
    s = link
    for metric, operator, limit in (
        ("link_errors_rising", "gte", 3),
        ("link_flapping", "gte", 3),
        ("link_speed_drop", "gte", 10),
    ):
        await s["rule"](metric, operator, limit)
    for i in range(4):
        await s["polled"](4 - i, [ether(rx_errors=i)])
    await s["evaluate"]()
    opened = [("firing", "warning", "link_errors_rising", 3.0)]
    assert await s["alerts"]() == opened
    # From here the device states link and speed only, as an SNMP poll with the built-in
    # interface columns does, and the earlier readings have left the window.
    await s["emptied"]()
    snmp = ether(oper_up=True, speed_mbps=1000)
    for minutes_ago in (2, 1, 0):
        await s["polled"](minutes_ago, [snmp])
    assert {r[3:11] for r in await stored(s)} == {(None,) * 8}
    for _ in range(2):
        await s["evaluate"]()
        # Errors are unknown, which is not "no errors": the alert stays as it was.
        assert await s["alerts"]() == opened
    assert await s["current"]() == [Measure("speed_drop", "ether1", 0)]
    # Control: were the unknown reported as zero, this same sequence would resolve the alert.
    stated = link_health.metrics
    monkeypatch.setattr(
        link_health, "metrics", lambda found: {"link_errors_rising": 0, **stated(found)}
    )
    (await alert_evaluator._get_redis()).counts.clear()
    await s["evaluate"]()
    assert [a[0] for a in await s["alerts"]()] == ["resolved", "resolved"]


async def test_a_small_change_of_speed_raises_no_alert_and_a_step_down_does(link):
    s = link
    # The rule every organization starts with.
    await s["rule"]("link_speed_drop", "gte", 10)
    for hours in (20, 10, 2):
        await s["polled"](hours * 60, [ether(speed_mbps=1000, oper_up=True)])
    # An interface whose reported speed follows its current rate: 0.1 percent lower.
    await s["polled"](2, [ether(speed_mbps=999, oper_up=True)])
    await s["evaluate"]()
    assert await s["current"]() == [Measure("speed_drop", "ether1", 0.1)]
    assert await s["alerts"]() == []
    # The port comes up at a tenth of its usual speed.
    await s["polled"](1, [ether(speed_mbps=100, oper_up=True)])
    await s["evaluate"]()
    assert await s["alerts"]() == [("firing", "warning", "link_speed_drop", 90.0)]


async def test_maintenance_holds_the_notification_for_a_finding(link, create_test_device, monkeypatch):  # fmt: skip
    s = link
    second = await create_test_device(s["db"], s["owner"].id, ip_address="192.0.2.22")
    await s["rule"]("link_flapping", "gte", 2)
    # An operator linked a channel to the rule. The real sender is replaced, nothing else.
    channel = {"id": str(uuid.uuid4()), "channel_type": "webhook"}
    monkeypatch.setattr(alert_evaluator, "_get_channels_for_rule", AsyncMock(return_value=[channel]))  # fmt: skip
    monkeypatch.setattr(alert_evaluator, "_dispatch_async", REAL_DISPATCH)
    sent = AsyncMock()
    monkeypatch.setattr("app.services.notification_service.dispatch_notifications", sent)
    await s["db"].execute(
        text("""INSERT INTO maintenance_windows(tenant_id,name,device_ids,start_at,end_at)
            VALUES(:t,'fixture',CAST(:d AS jsonb),now() - interval '1 hour',now() + interval '1 hour')"""),
        dict(t=s["owner"].id, d=json.dumps([str(s["device"].id)])),
    )
    await s["db"].commit()
    for i in range(3):
        await s["polled"](3 - i, [ether(link_downs=i)])
        await s["polled"](3 - i, [ether(link_downs=i)], second)
    await s["evaluate"]()
    await asyncio.sleep(0.2)
    # The alert is recorded, and nothing is announced or sent while the window is open.
    assert await s["alerts"]() == [("firing", "warning", "link_flapping", 2.0)]
    s["published"].assert_not_awaited()
    sent.assert_not_awaited()
    # The same finding on a device outside the window is sent once.
    await s["evaluate"](second)
    await asyncio.sleep(0.2)
    assert await s["alerts"](second) == [("firing", "warning", "link_flapping", 2.0)]
    assert sent.await_count == 1 and sent.await_args.args[0]["device_id"] == str(second.id)


async def test_a_newer_poller_that_did_not_learn_the_uptime_still_stores_its_readings(link):
    s = link
    await s["polled"](2, [ether(link_downs=1)])
    await s["polled"](1, [ether(link_downs=2)], uptime="")
    assert [r[-1] for r in await stored(s)] == [None, None]
    assert await s["current"]() == [Measure("flapping", "ether1", 1)]


async def test_the_service_role_may_store_and_read_and_nothing_more(link):
    s = link
    await s["polled"](1, [ether(link_downs=1)])
    service = s["service"]
    assert await service.scalar(WHO) == "tod_service"
    assert await service.scalar(text("SELECT count(*) FROM interface_health")) == 1
    for statement in ("UPDATE interface_health SET link_downs=0", "DELETE FROM interface_health"):
        await service.rollback()
        with pytest.raises(Exception, match="permission denied"):
            await service.execute(text(statement))
    await service.rollback()


async def test_old_rows_expire_and_an_organizations_rows_go_with_it(link):
    s = link
    # Kept for 14 days. Expiry works on whole days, so 16 days is past it and 12 is inside.
    await s["polled"](16 * 24 * 60, [ether(link_downs=1)])
    await s["polled"](12 * 24 * 60, [ether(link_downs=5)])
    await s["polled"](1, [ether(link_downs=2)])
    await s["polled"](1, [ether(link_downs=3)], s["theirs"], s["other"])
    # No policy job of its own: the hourly sweep drops link health with a short lock wait.
    assert not await s["db"].scalar(
        text("""SELECT count(*) FROM timescaledb_information.jobs
            WHERE hypertable_name='interface_health' AND proc_name='policy_retention'""")
    )
    await s["db"].commit()
    await s["db"].execute(text("SELECT public.drop_expired_telemetry(now() - interval '90 days')"))
    await s["db"].commit()
    assert [r[8] for r in await stored(s)] == [5, 2]
    await s["db"].execute(text("DELETE FROM tenants WHERE id=:t"), dict(t=s["owner"].id))
    await s["db"].commit()
    left = await s["db"].execute(text("SELECT tenant_id,link_downs FROM interface_health"))
    assert [tuple(r) for r in left] == [(s["other"].id, 3)]


async def test_a_new_organization_gets_the_link_rules_as_warnings_with_no_channel(
    link, client, auth_headers_factory
):
    s = link
    admin = await auth_headers_factory(s["db"], role="super_admin")
    made = await client.post(
        "/api/tenants",
        json={"name": f"link-rules-{uuid.uuid4().hex[:8]}"},
        headers=admin["headers"],
    )
    assert made.status_code in (200, 201), made.text
    rows = await s["db"].execute(
        text("""SELECT r.metric,r.operator,r.threshold,r.duration_polls,r.severity,r.enabled,
                r.is_default,(SELECT count(*) FROM alert_rule_channels c WHERE c.rule_id=r.id)
            FROM alert_rules r WHERE r.tenant_id=:t AND starts_with(r.metric,'link_') ORDER BY 1"""),
        dict(t=made.json()["id"]),
    )
    assert [(m, o, float(v), *rest) for m, o, v, *rest in rows] == [
        ("link_errors_rising", "gte", 3.0, 1, "warning", True, True, 0),
        ("link_flapping", "gte", 3.0, 1, "warning", True, True, 0),
        ("link_speed_drop", "gte", 10.0, 1, "warning", True, True, 0),
    ]
    # Packet loss has no rule yet: nothing supplies check results to it in this version.
    assert set(link_health.METRICS) - alerts_router.ALLOWED_METRICS == {"link_packet_loss"}


@pytest_asyncio.fixture
async def page(link, test_app, client, admin_engine, auth_headers_factory, monkeypatch):
    test_app.include_router(link_health_router.router, prefix="/api")
    _bind_session_factory(monkeypatch, api_key_service, admin_engine)
    s = link
    people, keepers = {}, {}
    for name in ("owner", "other"):
        tenant = str(s[name].id)
        people[name] = await auth_headers_factory(s["db"], role="viewer", existing_tenant_id=tenant)
        # A key is only honoured while the person who made it is an operator or an admin.
        keepers[name] = await auth_headers_factory(
            s["db"], role="operator", existing_tenant_id=tenant
        )

    async def get(who="owner", tenant=None, device=None, headers=None):
        return await client.get(
            f"/api/tenants/{(tenant or s['owner']).id}/devices/{(device or s['device']).id}/link-health",
            headers=headers or people[who]["headers"],
        )

    async def key(*scopes, who="owner"):
        made = await api_key_service.create_api_key(
            s["db"], s[who].id, uuid.UUID(str(keepers[who]["user_id"])), "fixture", list(scopes)
        )
        return {"Authorization": "Bearer " + made["key"]}

    return dict(s, get=get, key=key)


async def test_the_device_page_is_told_growth_findings_and_unknowns(page):
    s = page
    # A device that has never reported answers with nothing, not an error.
    empty = await s["get"]()
    assert empty.status_code == 200, empty.text
    assert empty.json()["items"] == [] and empty.json()["unnamed_link_downs"] == 0
    for i in range(4):
        await s["polled"](
            4 - i,
            [
                ether(link_downs=i, rx_errors=7, rx_drops=i * 2, oper_up=True),
                ether("ether2", oper_up=False),
            ],
        )
    await s["polled"](40, [ether("ether3", link_downs=1)])
    await s["event"](60, "link down", source="trap", trap_oid=link_health.LINK_DOWN_TRAP, if_index="88")  # fmt: skip
    told = (await s["get"]()).json()
    assert told["window_minutes"] == 15
    assert told["limits"] == {"flapping": 3, "errors_rising": 3, "speed_drop": 10}
    assert told["unnamed_link_downs"] == 1
    assert "packet_loss" not in json.dumps(told)
    # ether3 last reported 40 minutes ago: outside the window, so absent.
    assert [i["interface"] for i in told["items"]] == ["ether1", "ether2"]
    one, two = told["items"]
    assert (one["errors"], one["drops"], one["link_downs"], one["fcs_errors"]) == (0, 6, 3, None)
    assert one["measures"] == {"flapping": 3, "errors_rising": 0}
    assert one["findings"] == ["flapping"]
    assert (one["oper_up"], one["speed_mbps"], one["median_speed_mbps"]) == (True, None, None)
    # Zero growth is a number. A reading the device never gave is null and has no measure.
    assert (two["oper_up"], two["errors"], two["link_downs"]) == (False, None, None)
    assert (two["measures"], two["findings"]) == ({}, [])


async def test_the_device_page_is_told_when_a_cap_cut_what_was_examined(page, monkeypatch):
    s = page
    both = [ether(link_downs=0), ether("ether2", link_downs=0)]
    # ether2 never changes: its one stored row is from before the 15 minutes.
    await s["polled"](20, both)
    for i in range(6):
        await s["polled"](5 - i, [ether(link_downs=i), both[1]])
    for seconds_ago in (290, 170, 50):
        await s["event"](seconds_ago, "ether1" + link_health.LINK_DOWN_LOG)

    async def told():
        answer = (await s["get"]()).json()
        since = datetime.fromisoformat(answer["examined_from"])
        measured = [(i["interface"], i["link_downs"], i["measures"]["flapping"]) for i in answer["items"]]  # fmt: skip
        assert answer["window_minutes"] == 15
        return answer["cut"], since, measured, datetime.fromisoformat(answer["as_of"])

    cut, since, measured, as_of = await told()
    assert (cut, since) == ([], as_of - timedelta(minutes=15))
    assert measured == [("ether1", 5, 5), ("ether2", 0, 0)]
    # Room for three polls of the two interfaces, where six were made in the 15 minutes.
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 6)
    cut, since, measured, _ = await told()
    # Examined from the oldest poll read, two minutes before the fixture's clock.
    assert (cut, since) == (["samples"], s["now"] - timedelta(minutes=2))
    # What is reported is what that span shows: two link-downs counted, one log line. The
    # interface that never changed is still there, read from its row of 20 minutes ago.
    assert measured == [("ether1", 2, 2), ("ether2", 0, 0)]
    # The log lines alone: the newest two of three are read.
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 20_000)
    monkeypatch.setattr(link_health, "MAX_EVENTS", 2)
    cut, since, measured, _ = await told()
    assert (cut, since) == (["events"], s["now"] - timedelta(seconds=170))
    assert measured == [("ether1", 2, 2), ("ether2", 0, 0)]
    # Both: from the later of the two.
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 6)
    cut, since, measured, _ = await told()
    assert (cut, since) == (["events", "samples"], s["now"] - timedelta(minutes=2))
    assert measured == [("ether1", 2, 2), ("ether2", 0, 0)]


async def test_a_device_with_more_readings_and_link_downs_than_are_read_is_told_so(page):
    """The case the gate tests found: both caps passed by one, straight in the tables."""
    s = page
    p = dict(t=s["owner"].id, d=s["device"].id, now=s["now"])
    assert (link_health.MAX_SAMPLES, link_health.MAX_EVENTS) == (20_000, 1_000)
    await s["db"].execute(
        text("""INSERT INTO interface_health(time,tenant_id,device_id,interface,oper_up,link_downs)
            SELECT CAST(:now AS timestamptz) - n * interval '40 milliseconds',:t,:d,'ether1',true,0
            FROM generate_series(1,20001) n"""),
        p,
    )
    await s["db"].execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,
                binding_id,binding_revision,message,source_address,collector)
            SELECT CAST(:now AS timestamptz) - n * interval '500 milliseconds',gen_random_uuid(),
                :t,:d,'syslog','bound',gen_random_uuid(),1,'ether1 link down','192.0.2.21','main'
            FROM generate_series(1,1001) n"""),
        p,
    )
    await s["db"].commit()
    told = (await s["get"]()).json()
    assert told["cut"] == ["events", "samples"]
    # The oldest reading read is 800 seconds back and the oldest link-down 500: examined
    # from the later of the two, and the count is of that span, not of 15 minutes.
    assert datetime.fromisoformat(told["examined_from"]) == s["now"] - timedelta(seconds=500)
    assert told["window_minutes"] == 15
    (one,) = told["items"]
    assert (one["interface"], one["measures"]["flapping"]) == ("ether1", 1000)


async def test_the_device_page_route_keeps_organizations_and_scopes_apart(page):
    s = page
    for i in range(4):
        await s["polled"](4 - i, [ether(link_downs=i)])
        await s["polled"](4 - i, [ether(link_downs=0)], s["theirs"], s["other"])
    theirs = await s["get"]("other", s["other"], s["theirs"])
    assert [i["measures"] for i in theirs.json()["items"]] == [{"flapping": 0}]
    # Another organization's member, and that member asking for this device as their own.
    assert (await s["get"]("other")).status_code == 403
    assert (await s["get"]("other", s["other"], s["device"])).status_code == 404
    assert (await s["get"]("owner", s["owner"], s["theirs"])).status_code == 404
    # An API key needs devices:read, and reaches its own organization only.
    reader = await s["key"]("devices:read")
    allowed = await s["get"](headers=reader)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["items"][0]["findings"] == ["flapping"]
    assert (await s["get"](headers=await s["key"]("alerts:read"))).status_code == 403
    assert (
        await s["get"](tenant=s["other"], device=s["theirs"], headers=reader)
    ).status_code == 403
    outsider = await s["key"]("devices:read", who="other")
    assert (await s["get"](headers=outsider)).status_code == 403
    assert (
        await s["get"](tenant=s["other"], device=s["device"], headers=outsider)
    ).status_code == 404


async def test_a_link_rule_that_would_hold_at_zero_is_refused(link, client, auth_headers_factory):
    s = link
    who = await auth_headers_factory(
        s["db"], role="operator", existing_tenant_id=str(s["owner"].id)
    )
    rules = f"/api/tenants/{s['owner'].id}/alert-rules"

    def rule(metric, operator, threshold):
        return dict(
            name=f"{metric} {operator} {threshold}", metric=metric, operator=operator,
            threshold=threshold, duration_polls=1, severity="warning", enabled=True, channel_ids=[],
        )  # fmt: skip

    # With no link-downs, no rising errors and no drop the value is zero, and a quiet device
    # is not evaluated: a rule that is true at zero would never fire and never say so.
    for operator, threshold in (("lt", 1), ("lte", 0), ("lte", 5), ("gte", 0), ("gt", -1)):
        for metric in ("link_flapping", "link_errors_rising", "link_speed_drop"):
            refused = await client.post(
                rules, json=rule(metric, operator, threshold), headers=who["headers"]
            )
            assert refused.status_code == 422, (metric, operator, threshold, refused.text)
            assert "zero" in refused.json()["detail"]
    made = await client.post(rules, json=rule("link_flapping", "gte", 2), headers=who["headers"])
    assert made.status_code == 201, made.text
    changed = await client.put(
        f"{rules}/{made.json()['id']}", json=rule("link_flapping", "lt", 2), headers=who["headers"]
    )
    assert changed.status_code == 422, changed.text
    kept = await s["db"].scalar(
        text("SELECT operator FROM alert_rules WHERE id=:id"), dict(id=made.json()["id"])
    )
    assert kept == "gte"
    # Other metrics keep their comparisons.
    low = await client.post(rules, json=rule("signal_strength", "lt", -75), headers=who["headers"])
    assert low.status_code == 201, low.text


async def test_a_link_rule_cannot_be_previewed_and_says_why(link, client, auth_headers_factory):
    s = link
    who = await auth_headers_factory(s["db"], role="viewer", existing_tenant_id=str(s["owner"].id))
    preview = f"/api/tenants/{s['owner'].id}/alert-rules/preview"
    refused = await client.get(
        preview,
        params=dict(metric="link_flapping", operator="gte", threshold=3),
        headers=who["headers"],
    )
    assert refused.status_code == 422, refused.text
    assert "preview" in refused.json()["detail"] and "link" in refused.json()["detail"].lower()
    other = await client.get(
        preview, params=dict(metric="cpu_load", operator="gt", threshold=90), headers=who["headers"]
    )
    assert other.status_code == 200, other.text


async def test_the_migration_gives_existing_organizations_three_rules_and_the_system_one_none(link):
    s = link
    spec = importlib.util.spec_from_file_location(
        "link_health_migration",
        Path(__file__).parents[2] / "alembic/versions/079_link_health.py",
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    system = uuid.UUID(int=0)
    await s["db"].execute(
        text("INSERT INTO tenants(id,name) VALUES(:id,'System') ON CONFLICT DO NOTHING"),
        dict(id=system),
    )
    # One organization already has its own flapping rule: it is left as it is.
    mine = await s["rule"]("link_flapping", "gte", 9)

    async def link_rules(tenant):
        found = await s["db"].execute(
            text("""SELECT metric,operator,threshold,severity,enabled,is_default,
                    (SELECT count(*) FROM alert_rule_channels c WHERE c.rule_id=r.id)
                FROM alert_rules r WHERE tenant_id=:t AND starts_with(metric,'link_') ORDER BY 1"""),
            dict(t=tenant),
        )
        return [(m, o, float(v), *rest) for m, o, v, *rest in found]

    for _ in range(2):  # running it again adds nothing
        await s["db"].execute(text(migration.SEED))
        await s["db"].commit()
        assert await link_rules(s["other"].id) == [
            ("link_errors_rising", "gte", 3.0, "warning", True, True, 0),
            ("link_flapping", "gte", 3.0, "warning", True, True, 0),
            ("link_speed_drop", "gte", 10.0, "warning", True, True, 0),
        ]
        assert [r[:3] for r in await link_rules(s["owner"].id)] == [
            ("link_errors_rising", "gte", 3.0),
            ("link_flapping", "gte", 9.0),
            ("link_speed_drop", "gte", 10.0),
        ]
        assert await link_rules(system) == []
    assert mine is not None
    # It is that one condition that keeps the System organization out: without it, it gets three.
    assert migration.SYSTEM in migration.SEED
    await s["db"].execute(text(migration.SEED.replace(migration.SYSTEM, "true")))
    assert len(await link_rules(system)) == 3
    await s["db"].rollback()
    assert await link_rules(system) == []
