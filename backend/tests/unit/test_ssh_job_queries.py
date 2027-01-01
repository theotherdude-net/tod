"""Job lookups use a typed, reusable statement and bind the requested UUID."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import Select

from app.models.config_template import TemplatePushJob
from app.models.firmware import FirmwareUpgradeJob
from app.services import template_service, upgrade_service


@pytest.mark.parametrize(
    "worker,run,job",
    [
        (template_service, template_service._run_single_push, TemplatePushJob),
        (upgrade_service, upgrade_service._run_upgrade, FirmwareUpgradeJob),
    ],
)
async def test_missing_ssh_job_stops_after_one_bound_select(monkeypatch, worker, run, job):
    result = MagicMock()
    result.fetchone.return_value = None
    session = AsyncMock()
    session.execute.return_value = result
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session
    monkeypatch.setattr(worker, "AdminAsyncSessionLocal", factory)

    job_id = str(uuid4())
    await run(job_id)

    session.execute.assert_awaited_once()
    statement, parameters = session.execute.await_args.args
    assert isinstance(statement, Select)
    assert statement.selected_columns.id.shares_lineage(job.id)
    assert parameters == {"job_id": job_id}
    assert job_id not in str(statement)
    session.commit.assert_not_awaited()
