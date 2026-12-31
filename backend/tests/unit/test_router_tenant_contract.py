"""The two existing route families intentionally expose different 403 details."""

from importlib import import_module
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app import database
from app.middleware import tenant_context

SHORT = (
    "alerts firmware events reports api_keys maintenance_windows audit_logs transparency".split()
)
LONG = (
    "metrics config_history device_logs templates remote_access clients devices "
    "config_backups winbox_remote"
).split()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", SHORT + LONG)
async def test_router_tenant_contract(name, monkeypatch):
    router = import_module("app.routers." + name)
    check = router._check_tenant_access
    target, db = uuid4(), AsyncMock()
    select = AsyncMock()
    for module in (database, tenant_context, router):
        if hasattr(module, "set_tenant_context"):
            monkeypatch.setattr(module, "set_tenant_context", select)

    for role in ("viewer", "operator", "tenant_admin", "api_key"):
        user = tenant_context.CurrentUser(uuid4(), target, role)
        assert await check(user, target, db) is None
        with pytest.raises(HTTPException) as exc:
            await check(user, uuid4(), db)
        assert exc.value.status_code == 403
        assert exc.value.detail == (
            "Access denied to this tenant"
            if name in SHORT
            else "Access denied: you do not belong to this tenant."
        )
    select.assert_not_awaited()
    admin = tenant_context.CurrentUser(uuid4(), None, "super_admin")
    assert await check(admin, target, db) is None
    select.assert_awaited_once_with(db, str(target))
    select.side_effect = RuntimeError("context failed")
    with pytest.raises(RuntimeError, match="context failed"):
        await check(admin, target, db)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["remote_access", "winbox_remote"])
async def test_remote_lookup_and_source(name):
    from types import SimpleNamespace
    from unittest.mock import Mock

    router = import_module("app.routers." + name)
    request = SimpleNamespace(headers={}, client=None)
    assert router._source_ip(request) is None
    request.client = SimpleNamespace(host="192.0.2.1")
    assert router._source_ip(request) == request.client.host
    request.headers["x-real-ip"] = "192.0.2.2"
    assert router._source_ip(request) == "192.0.2.2"

    tenant, device = uuid4(), uuid4()
    result = Mock()
    db = AsyncMock()
    db.execute.return_value = result
    result.scalar_one_or_none.return_value.device_type = "routeros"
    assert await router._get_device(db, tenant, device) is result.scalar_one_or_none.return_value
    query = db.execute.await_args.args[0]
    assert {c.left.key: c.right.value for c in query.whereclause.clauses} == {
        "id": device,
        "tenant_id": tenant,
    }
    result.scalar_one_or_none.return_value = None
    with pytest.raises(HTTPException) as error:
        await router._get_device(db, tenant, device)
    assert (error.value.status_code, error.value.detail) == (404, "Device not found")
