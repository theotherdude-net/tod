from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.middleware.tenant_context import CurrentUser
from app.middleware.rate_limit import limiter
from app.routers import remote_access


async def test_direct_winbox_route_opens_no_tunnel(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    tenant, device = uuid4(), uuid4()
    user = CurrentUser(uuid4(), tenant, "operator")
    access = AsyncMock()
    get_device = AsyncMock()
    nats = AsyncMock()
    monkeypatch.setattr(remote_access, "_check_tenant_access", access)
    monkeypatch.setattr(remote_access, "_get_device", get_device)
    monkeypatch.setattr(remote_access, "_get_nats", nats)

    with pytest.raises(HTTPException) as result:
        await remote_access.open_winbox_session(
            tenant,
            device,
            Request({"type": "http", "path": "/winbox-session", "headers": []}),
            user,
            AsyncMock(),
        )

    assert result.value.status_code == 410
    access.assert_awaited_once()
    get_device.assert_awaited_once()
    nats.assert_not_awaited()


async def test_direct_winbox_route_keeps_tenant_scope(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    tenant, device = uuid4(), uuid4()
    user = CurrentUser(uuid4(), uuid4(), "operator")
    access = AsyncMock(side_effect=HTTPException(403, "Forbidden"))
    get_device = AsyncMock()
    monkeypatch.setattr(remote_access, "_check_tenant_access", access)
    monkeypatch.setattr(remote_access, "_get_device", get_device)

    with pytest.raises(HTTPException) as result:
        await remote_access.open_winbox_session(
            tenant,
            device,
            Request({"type": "http", "path": "/winbox-session", "headers": []}),
            user,
            AsyncMock(),
        )

    assert result.value.status_code == 403
    get_device.assert_not_awaited()
