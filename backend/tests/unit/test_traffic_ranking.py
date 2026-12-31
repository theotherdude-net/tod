from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.middleware.tenant_context import CurrentUser


@pytest.mark.asyncio
async def test_peak_timeout_does_not_retry_or_block_name_order(monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from app.routers import metrics

    tenant = uuid4()
    user = CurrentUser(uuid4(), tenant, "viewer")
    summary = AsyncMock(side_effect=[TimeoutError(), [{"hostname": "router"}]])
    monkeypatch.setattr(metrics, "_summary", summary)
    timeout = MagicMock(wraps=asyncio.timeout)
    monkeypatch.setattr(metrics.asyncio, "timeout", timeout)
    with pytest.raises(HTTPException) as err:
        await metrics.fleet_inventory(tenant, "7d", user, AsyncMock())
    assert err.value.status_code == 504
    assert summary.await_count == 1
    assert await metrics.fleet_inventory(tenant, None, user, AsyncMock()) == [
        {"hostname": "router"}
    ]
    timeout.assert_called_once_with(15)


@pytest.mark.asyncio
async def test_all_org_ranking_reads_each_org_in_scope_and_keeps_order(monkeypatch):
    from app.routers import metrics

    one, two = uuid4(), uuid4()
    rows = [{"tenant_id": t, "id": uuid4()} for t in (one, two, one)]
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.mappings.return_value = rows
    calls = []

    async def scope(session, tenant):
        calls.append(tenant)

    async def peaks(session, devices, span):
        assert span == "6h"
        assert {str(d["tenant_id"]) for d in devices} == {calls[-1]}
        for d in devices:
            d["peak_bps"] = len(calls)

    monkeypatch.setattr(metrics, "set_tenant_context", scope)
    monkeypatch.setattr(metrics, "_add_peaks", peaks)
    result = await metrics.fleet_inventory(
        None, "6h", CurrentUser(uuid4(), None, "super_admin"), db
    )
    assert calls == [str(one), str(two), "super_admin"]
    assert [d["peak_bps"] for d in result] == [1, 2, 1]


@pytest.mark.asyncio
async def test_all_org_workspace_scopes_maintenance_and_restores_admin(monkeypatch):
    from fastapi import HTTPException

    from app.routers import metrics

    one, two = uuid4(), uuid4()
    db = AsyncMock()
    db.scalars.return_value = [one, two]
    calls = []

    async def scope(session, tenant):
        calls.append(tenant)

    async def query(statement, params):
        org = params["tenant"]
        assert str(org) == calls[-1]
        assert "d.tenant_id=:tenant" in str(statement)
        row = dict(
            hostname="z" if org == one else "a", device_type="routeros", in_maintenance=org == one
        )
        result = MagicMock()
        result.mappings.return_value = [row]
        return result

    db.execute.side_effect = query
    monkeypatch.setattr(metrics, "set_tenant_context", scope)
    monkeypatch.setattr(metrics, "workspace", lambda devices, options: devices)
    opts = metrics.Workspace(mode="devices")
    with pytest.raises(HTTPException) as err:
        await metrics.fleet_workspace(opts, None, CurrentUser(uuid4(), one, "viewer"), db)
    assert err.value.status_code == 403
    db.scalars.assert_not_awaited()
    result = await metrics.fleet_workspace(
        opts, None, CurrentUser(uuid4(), None, "super_admin"), db
    )
    assert calls == [str(one), str(two), "super_admin"]
    assert [d["in_maintenance"] for d in result] == [False, True]


@pytest.mark.asyncio
async def test_map_status_scope_and_sparse_recovery(monkeypatch):
    from fastapi import HTTPException

    from app.routers import metrics

    a, b = uuid4(), uuid4()
    db = AsyncMock()
    db.scalars.return_value = [a, b]
    scopes = []

    async def scope(session, tenant):
        scopes.append(tenant)

    async def query(statement, params):
        assert str(params["tenant"]) == scopes[-1]
        result = MagicMock()
        result.one.return_value = (100, changes.get(params["tenant"]))
        return result

    changes = {
        a: {"one": {"status": "offline", "maintenance": True}},
        b: {"two": {"status": "unknown", "maintenance": False}},
    }
    monkeypatch.setattr(metrics, "set_tenant_context", scope)
    db.execute.side_effect = query
    with pytest.raises(HTTPException) as denied:
        await metrics.map_status(None, CurrentUser(uuid4(), a, "viewer"), db)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as foreign:
        await metrics.map_status(b, CurrentUser(uuid4(), a, "viewer"), db)
    assert foreign.value.status_code == 403
    db.execute.assert_not_awaited()
    db.scalars.assert_not_awaited()
    admin = CurrentUser(uuid4(), None, "super_admin")
    result = await metrics.map_status(None, admin, db)
    assert result == {"mapped": 200, "exceptions": changes[a] | changes[b]}
    assert scopes == [str(a), str(b), "super_admin"]
    changes.clear()
    assert await metrics.map_status(None, admin, db) == {"mapped": 200, "exceptions": {}}
