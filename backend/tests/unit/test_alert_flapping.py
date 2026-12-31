"""A rule that hovers at its limit and then stays over it: one alert, and it is heard about.

The evaluator runs for real. Redis and the alert rows are in-memory stand-ins that keep
the same notion of an open alert as the database statements: unresolved, firing or flapping.
"""

import asyncio

import pytest

from app.services import alert_evaluator as ae

RULE = dict(
    id="11111111-1111-1111-1111-111111111111", name="CPU high", metric="cpu_load", operator="gt",
    threshold=90.0, duration_polls=1, severity="warning", device_id=None, group_id=None,
    site_id=None, tag_id=None,
)  # fmt: skip
DEVICE, TENANT = "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"
WINDOW = 600


class Redis:
    def __init__(self):
        self.counts, self.sets = {}, {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds):
        pass

    async def delete(self, *keys):
        for key in keys:
            self.counts.pop(key, None)

    async def zadd(self, key, members):
        self.sets.setdefault(key, {}).update(members)

    async def zremrangebyscore(self, key, low, high):
        self.sets[key] = {m: v for m, v in self.sets.get(key, {}).items() if v > high}

    async def zcard(self, key):
        return len(self.sets.get(key, {}))


@pytest.fixture
def world(monkeypatch):
    clock, rows, sent, redis = [1_000_000.0], [], [], Redis()
    held = [False]

    def unresolved(*statuses):
        return [r for r in rows if r["status"] in statuses and not r["resolved"]]

    async def state(device):
        late = {
            r["rule_id"]
            for r in unresolved("flapping")
            if r["at"] <= clock[0] - WINDOW and not held[0]
        }
        return [], {r["rule_id"] for r in unresolved("firing", "flapping")}, late

    async def create(**event):
        rows.append(dict(event, resolved=event["status"] == "resolved", at=clock[0]))
        return dict(event, id=str(len(rows)))

    async def resolve(device, rule_id, metric=None):
        for r in unresolved("firing", "flapping"):
            r.update(resolved=True, status="resolved")
        return False

    async def promote(device, tenant, rule_id):
        late = [r for r in unresolved("flapping") if r["at"] <= clock[0] - WINDOW]
        for r in late:
            r["status"] = "firing"
        return dict(late[0], id="promoted", status="firing") if late else None

    async def dispatch(event, channels, hostname):
        sent.append(event["status"])

    async def channels(rule_id):
        return [dict(id="c", channel_type="webhook")]

    async def answer(value):
        return value

    monkeypatch.setattr(ae, "_get_rules_for_tenant", lambda tenant: answer([RULE]))
    monkeypatch.setattr(ae, "_get_device_alert_state", state)
    monkeypatch.setattr(ae, "_create_alert_event", create)
    monkeypatch.setattr(ae, "_resolve_alert", resolve)
    monkeypatch.setattr(ae, "_promote_flapping", promote, raising=False)
    monkeypatch.setattr(ae, "_get_channels_for_rule", channels)
    monkeypatch.setattr(ae, "_dispatch_async", dispatch)
    monkeypatch.setattr(ae, "_get_device_hostname", lambda device: answer("router"))
    monkeypatch.setattr(ae, "_get_redis", lambda: answer(redis))
    monkeypatch.setattr(ae.time, "time", lambda: clock[0])

    async def poll(cpu, times=1):
        for _ in range(times):
            await ae.evaluate(DEVICE, TENANT, "health", {"health": {"cpu_load": str(cpu)}})
            await asyncio.sleep(0)
            clock[0] += 60

    poll.rows, poll.sent, poll.unresolved, poll.held, poll.redis = (
        rows,
        sent,
        unresolved,
        held,
        redis,
    )
    return poll


async def test_hovering_then_staying_over_the_limit_is_one_alert_that_is_heard_about(world):
    for cpu in (95, 10, 95, 10):
        await world(cpu)
    assert world.sent == ["firing", "resolved", "firing", "resolved"]
    assert len(world.rows) == 4
    # The fifth change in ten minutes: stored as flapping, and nothing is sent yet.
    await world(95)
    assert [r["status"] for r in world.unresolved("firing", "flapping")] == ["flapping"]
    assert len(world.sent) == 4
    # It stays over the limit. No further rows, and no further "changes" are counted.
    await world(95, times=8)
    assert len(world.rows) == 5
    assert len(world.unresolved("firing", "flapping")) == 1
    assert len(world.sent) == 4
    # Still open ten minutes after it opened: said once, and only once.
    await world(95, times=2)
    assert world.sent[4:] == ["firing"]
    assert [r["status"] for r in world.unresolved("firing", "flapping")] == ["firing"]
    await world(95, times=110)
    assert world.sent[4:] == ["firing"]
    assert len(world.rows) == 5
    # It recovers: the one alert resolves, and none is left open.
    await world(10)
    assert world.unresolved("firing", "flapping") == []
    assert world.sent[4:] == ["firing", "resolved"]


async def test_only_real_changes_count_towards_flapping(world):
    await world(95)
    # Thirty polls over the limit are one change, not thirty.
    await world(95, times=30)
    assert len(world.rows) == 1 and world.sent == ["firing"]
    await world(10)
    await world(95)
    # Three changes in ten minutes is not flapping: it fires and is sent.
    assert world.sent == ["firing", "resolved", "firing"]
    assert [r["status"] for r in world.rows] == ["resolved", "resolved", "firing"]


async def test_an_alert_that_stops_flapping_before_the_window_passes_is_not_announced(world):
    for cpu in (95, 10, 95, 10, 95):
        await world(cpu)
    await world(95, times=3)
    await world(10)
    assert world.unresolved("firing", "flapping") == []
    # Two firings and two recoveries were sent before flapping began, and nothing since.
    assert world.sent == ["firing", "resolved", "firing", "resolved"]


async def test_maintenance_holds_the_late_notice_until_the_window_ends(world):
    for cpu in (95, 10, 95, 10, 95):
        await world(cpu)
    world.held[0] = True
    await world(95, times=15)
    assert len(world.sent) == 4
    assert [r["status"] for r in world.unresolved("firing", "flapping")] == ["flapping"]
    world.held[0] = False
    await world(95, times=2)
    assert world.sent[4:] == ["firing"]
