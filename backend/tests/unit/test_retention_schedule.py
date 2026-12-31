"""Check results and link health expire in the hourly sweep, whatever the collector setting."""

import pytest

from app.services import retention_service


@pytest.mark.asyncio
@pytest.mark.parametrize("collector", [False, True])
async def test_the_sweep_is_scheduled_with_the_collector_off(monkeypatch, collector):
    monkeypatch.setattr(retention_service.settings, "TOD_COLLECTOR", collector)
    await retention_service.start_retention_scheduler()
    try:
        assert retention_service._scheduler.get_job("telemetry_retention")
    finally:
        await retention_service.stop_retention_scheduler()


@pytest.mark.asyncio
@pytest.mark.parametrize("timed_out", [True, False])
async def test_pending_work_retries_without_waiting_an_hour(monkeypatch, timed_out):
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from app import database

    monkeypatch.setattr(database, "engine", MagicMock())

    async def interrupted(*args, **kwargs):
        if timed_out:
            raise TimeoutError
        return []

    monkeypatch.setattr(retention_service, "sweep", interrupted)
    await retention_service.start_retention_scheduler()
    try:
        job = retention_service._scheduler.get_job("telemetry_retention")
        await job.func(*job.args, **job.kwargs)
        retry = retention_service._scheduler.get_job("telemetry_retention").next_run_time
        assert 0 < (retry - datetime.now(UTC)).total_seconds() <= 15
    finally:
        await retention_service.stop_retention_scheduler()
