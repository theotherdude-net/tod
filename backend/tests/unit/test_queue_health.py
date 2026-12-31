"""The System Health line about readings that wait for storage or were discarded."""

from datetime import UTC, datetime, timedelta

import pytest

from app.services import queue_health as q

NOW = datetime(2026, 12, 25, 22, 30, tzinfo=UTC)
KIND = "health and traffic readings"


def ago(**k):
    return NOW - timedelta(**k)


@pytest.mark.parametrize(
    "late,lost,spans,ok,said",
    [
        (0, False, {}, True, "Stored as they arrive"),
        (119, False, {}, True, "Stored as they arrive"),
        (180, False, {}, False, "storing health and traffic readings 3 minutes late"),
        (900, True, {KIND: (NOW, NOW)}, False, "is discarding health and traffic readings"),
        (0, False, {KIND: (ago(minutes=80), ago(minutes=30))}, False,
         "discarded between 2026-12-25 21:10 and 2026-12-25 22:00 UTC"),
        # Hours later the gap is still named, and the check no longer fails for it.
        (0, False, {KIND: (ago(hours=6), ago(hours=5))}, True, "missing from graphs"),
    ],
)  # fmt: skip
def test_line(late, lost, spans, ok, said):
    line = q.describe({KIND: (timedelta(seconds=late), lost)}, spans, NOW)
    assert (line["name"], line["ok"]) == ("Stored readings", ok)
    assert said in line["detail"]


class Memory:
    value = None

    async def get(self, key):
        return self.value

    async def set(self, key, value, ex):
        assert ex == 86_400
        self.value = value


@pytest.mark.asyncio
async def test_loss_is_remembered_as_one_span_then_forgotten():
    memory = Memory()
    await q._remember(memory, [KIND], ago(minutes=90))
    await q._remember(memory, [KIND], ago(minutes=60))
    assert await q._remember(memory, [], NOW) == {KIND: (ago(minutes=90), ago(minutes=60))}
    # A loss much later is its own span.
    later = NOW + timedelta(hours=3)
    assert await q._remember(memory, [KIND], later) == {KIND: (later, later)}
    assert await q._remember(memory, [], later + timedelta(hours=25)) == {}


@pytest.mark.asyncio
async def test_unreachable_broker_is_said(monkeypatch):
    from app.services import event_publisher

    async def refuse():
        raise OSError

    monkeypatch.setattr(event_publisher, "_get_nats", refuse)
    line = await q.stored_readings(NOW)
    assert not line["ok"] and "Could not check" in line["detail"]
