import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.middleware.tenant_context import CurrentUser
from app.routers import winbox_remote as winbox


@pytest.mark.parametrize(
    "role,owner,allowed",
    [
        ("operator", False, False),
        ("tenant_admin", False, False),
        ("operator", True, True),
        ("super_admin", False, True),
    ],
)
async def test_remote_session_access(monkeypatch, role, owner, allowed):
    tenant, device, session = uuid4(), uuid4(), uuid4()
    user = CurrentUser(uuid4(), tenant, role)
    timestamp = "2026-12-23T12:00:00+00:00"
    record = dict(
        tenant_id=str(tenant),
        device_id=str(device),
        session_id=str(session),
        user_id=str(user.user_id if owner else uuid4()),
        status="active",
        created_at=timestamp,
        expires_at=timestamp,
        max_expires_at=timestamp,
        tunnel_id="test",
    )
    redis = AsyncMock()
    redis.scan.return_value = (0, ["test"])
    redis.get.return_value = json.dumps(record)
    monkeypatch.setattr(winbox, "_get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(winbox, "_get_session_from_redis", AsyncMock(return_value=record))
    for name in (
        "worker_terminate_session",
        "_close_tunnel",
        "_delete_session_from_redis",
        "log_action",
    ):
        monkeypatch.setattr(winbox, name, AsyncMock(return_value=True))
    db = AsyncMock()
    request = Request({"type": "http", "headers": []})
    items = await winbox.list_winbox_remote_sessions(tenant, device, user, db)
    assert [item.session_id for item in items] == ([session] if allowed else [])
    if allowed:
        assert (
            await winbox.get_winbox_remote_session(tenant, device, session, user, db)
        ).session_id == session
        await winbox.terminate_winbox_remote_session(tenant, device, session, request, user, db)
        winbox.worker_terminate_session.assert_awaited_once_with(str(session))
        winbox._delete_session_from_redis.assert_awaited_once_with(str(session))
    else:
        with pytest.raises(HTTPException) as status:
            await winbox.get_winbox_remote_session(tenant, device, session, user, db)
        with pytest.raises(HTTPException) as close:
            await winbox.terminate_winbox_remote_session(tenant, device, session, request, user, db)
        assert status.value.status_code == close.value.status_code == 404
        winbox.worker_terminate_session.assert_not_awaited()
        winbox._close_tunnel.assert_not_awaited()
        winbox._delete_session_from_redis.assert_not_awaited()
    assert not winbox._can_manage_session(record, user, uuid4(), device)
    assert not winbox._can_manage_session(record, user, tenant, uuid4())
