from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import templates


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["pause", "resume", "abort"])
async def test_control_only_changes_waiting_targets(action, monkeypatch):
    rows = MagicMock()
    jobs = [
        SimpleNamespace(status=s)
        for s in ("committed", "failed", "paused" if action == "resume" else "pending")
    ]
    rows.scalars.return_value.all.return_value = jobs
    db = AsyncMock()
    db.execute.return_value = rows
    monkeypatch.setattr(templates, "_check_tenant_access", AsyncMock())
    start = AsyncMock()
    monkeypatch.setattr(templates.template_service, "push_to_devices", start)
    tenant, rollout = uuid4(), uuid4()
    await templates.control_push(tenant, rollout, action, db=db)
    assert [j.status for j in jobs] == [
        "committed",
        "failed",
        {"pause": "paused", "resume": "pending", "abort": "aborted"}[action],
    ]
    db.commit.assert_awaited_once()
    assert start.call_count == int(action == "resume")
    with pytest.raises(HTTPException) as exc:
        await templates.control_push(tenant, rollout, action, db=db)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,found,expected", [("viewer", True, 403), ("admin", False, 409), ("admin", True, 200)]
)
async def test_pause_running_firmware(monkeypatch, role, found, expected):
    from app.routers import firmware

    monkeypatch.setattr(firmware, "_check_tenant_access", AsyncMock())
    monkeypatch.setattr(firmware, "_require_tenant_rollout", AsyncMock())
    db = AsyncMock()
    rows = MagicMock()
    rows.first.return_value = (uuid4(),) if found else None
    db.execute.return_value = rows
    tenant, group = uuid4(), uuid4()
    try:
        result = await firmware.pause_rollout_endpoint.__wrapped__(
            None, tenant, group, SimpleNamespace(role=role), db
        )
    except HTTPException as exc:
        assert exc.status_code == expected
        db.commit.assert_not_awaited()
    else:
        assert expected == 200 and result == {"status": "paused"}
        db.commit.assert_awaited_once()
    if role == "viewer":
        db.execute.assert_not_awaited()
    else:
        query, params = db.execute.await_args.args
        assert params == {"tenant_id": tenant, "group_id": group}
        assert "status = 'pending'" in str(query) and "scheduled_at <= now()" in str(query)


@pytest.mark.asyncio
async def test_restore_only_future_timers(monkeypatch):
    from datetime import datetime, timezone

    from app.services import upgrade_service as service

    session = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session
    monkeypatch.setattr(service, "AdminAsyncSessionLocal", factory)
    single, group = MagicMock(), MagicMock()
    monkeypatch.setattr(service, "schedule_upgrade", single)
    monkeypatch.setattr(service, "schedule_mass_upgrade", group)
    when = datetime.now(timezone.utc)
    session.execute.return_value = [("group", None, when), (None, "job", when)]
    await service.restore_upgrade_timers()
    sql = str(session.execute.await_args.args[0])
    assert "status = 'scheduled' AND scheduled_at > now()" in sql
    single.assert_called_once_with("job", when)
    group.assert_called_once_with("group", when)
