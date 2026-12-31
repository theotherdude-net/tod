"""Two API schedulers can see the same due device. Only one may capture it."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from app.config import settings
from app.services import backup_scheduler as scheduler
from app.services import backup_service

pytestmark = pytest.mark.integration


@pytest.fixture
def captures(monkeypatch):
    capture = AsyncMock(return_value={})
    monkeypatch.setattr(backup_service, "run_backup", capture)
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = AsyncMock()
    monkeypatch.setattr(scheduler, "AdminAsyncSessionLocal", factory)
    return capture


async def scheduled_job(monkeypatch, rows):
    timers = MagicMock()
    timers.get_jobs.return_value = []
    monkeypatch.setattr(scheduler, "_scheduler", timers)
    monkeypatch.setattr(scheduler, "_load_effective_schedules", AsyncMock(return_value=rows))
    await scheduler.sync_schedules()
    job = timers.add_job.call_args
    await job.args[0](*job.kwargs["args"])


async def test_each_device_once_per_utc_minute(monkeypatch, captures):
    now = 1800000000
    monkeypatch.setattr(scheduler, "time", lambda: now, raising=False)
    tenant, other, device = uuid4(), uuid4(), uuid4()
    rows = [
        SimpleNamespace(tenant_id=t, device_id=d, enabled=True, cron_expression="* * * * *")
        for t, d in [(tenant, device), (other, device), (tenant, uuid4())]
    ]
    first = scheduled_job(monkeypatch, rows)
    second = scheduled_job(monkeypatch, rows[::-1])
    await asyncio.gather(first, second)
    expected = {(str(row.tenant_id), str(row.device_id)) for row in rows}
    assert captures.await_count == len(expected)
    assert {
        (c.kwargs["tenant_id"], c.kwargs["device_id"]) for c in captures.await_args_list
    } == expected
    assert all(c.kwargs["trigger_type"] == "scheduled" for c in captures.await_args_list)

    # A fresh timer in the same minute must not repeat completed work.
    await scheduled_job(monkeypatch, rows)
    assert captures.await_count == len(expected)
    async with Redis.from_url(settings.REDIS_URL) as redis:
        for t, d in expected:
            assert 0 < await redis.ttl(f"backup:scheduled:{t}:{d}:{now // 60}") <= 120
    now += 60
    await scheduled_job(monkeypatch, rows)
    assert captures.await_count == 2 * len(expected)


async def test_uncertain_capture_is_not_repeated(monkeypatch, captures):
    monkeypatch.setattr(scheduler, "time", lambda: 1800000000, raising=False)
    rows = [
        SimpleNamespace(tenant_id=uuid4(), device_id=uuid4(), enabled=True, cron_expression=None)
    ]
    captures.side_effect = TimeoutError("no reply")
    for _ in range(2):
        await scheduled_job(monkeypatch, rows)
    captures.assert_awaited_once()


async def test_unavailable_claims_fail_closed(monkeypatch, captures, caplog):
    rows = [
        SimpleNamespace(tenant_id=uuid4(), device_id=uuid4(), enabled=True, cron_expression=None)
    ]
    monkeypatch.setattr(Redis, "from_url", MagicMock(side_effect=TimeoutError("private detail")))
    await scheduled_job(monkeypatch, rows)
    captures.assert_not_awaited()
    assert "Scheduled backup claim failed" in caplog.text
    assert "private detail" not in caplog.text


async def test_claims_span_batches_and_keep_device_order(monkeypatch):
    devices = [{"tenant_id": str(uuid4()), "device_id": str(uuid4())} for _ in range(257)]
    run = AsyncMock()
    monkeypatch.setattr(scheduler, "_run_scheduled_backups", run)
    await scheduler._claim_scheduled_backups([*devices, devices[0]])
    run.assert_awaited_once_with(devices)
