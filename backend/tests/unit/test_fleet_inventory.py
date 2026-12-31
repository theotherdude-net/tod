from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database import get_db
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers.metrics import attach_uplinks, router


@pytest.mark.parametrize(
    "role,scope,expected",
    [
        ("viewer", "own", 200),
        ("viewer", "other", 403),
        ("viewer", "all", 403),
        ("api_key", "own", 403),
        ("super_admin", "all", 200),
    ],
)
def test_inventory_scope_and_projection(role, scope, expected):
    tenant = uuid4()
    user = CurrentUser(uuid4(), tenant, role, ["devices:read"])
    db = AsyncMock()
    rows = MagicMock()
    rows.mappings.return_value = [{"device_type": "routeros", "id": uuid4()}]
    db.execute.return_value = rows
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    params = {} if scope == "all" else {"tenant_id": str(tenant if scope == "own" else uuid4())}
    with TestClient(app) as client:
        response = client.get("/fleet/inventory", params=params)
    assert response.status_code == expected
    if expected == 403:
        db.execute.assert_not_awaited()
        return
    db.execute.assert_awaited_once()
    query, bindings = db.execute.await_args.args
    assert "wireless_links" not in str(query)
    assert ("WHERE d.tenant_id=:tenant" in str(query)) == (scope == "own")
    assert bindings["tenant"] == (tenant if scope == "own" else None)
    assert "peak_bps" not in response.json()[0]


def test_inventory_keeps_unifi_eligibility_without_topology_fields():
    devices = [dict(device_type="snmp", id=i, unifi_linked=False) for i in range(3)]
    attach_uplinks(
        devices,
        [dict(device=str(i), integration_id=1, site_id=1, subject=i, parent=0) for i in range(2)],
    )
    assert [d["unifi_linked"] for d in devices] == [True, True, False]
    assert all("upstream_id" not in d for d in devices)
