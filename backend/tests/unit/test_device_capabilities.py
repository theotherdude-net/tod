"""The capability answer for one device: per provider, per caller, and refusals."""

import json
from pathlib import Path
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from app.middleware import tenant_context
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers import devices
from app.schemas.device import DeviceResponse
from app.services import api_key_service, device_capabilities

CASES = json.loads((Path(__file__).parents[1] / "fixtures/providers.json").read_text())
ANY_KIND = ["inventory", "alerts"]
ROUTEROS = ["configuration", "backups", "terminal", "firmware"]
EVERY = ANY_KIND + ROUTEROS
STATES = {"supported", "unsupported", "unavailable", "unknown", "denied"}


def device(row=CASES[0], status="online"):
    return DeviceResponse(
        id=uuid4(),
        hostname="demo",
        ip_address="192.0.2.10",
        api_port=8728,
        api_ssl_port=8729,
        status=status,
        device_type=row["device_type"],
        unifi_linked=row["unifi_linked"],
        tenant_id=uuid4(),
        created_at="2026-01-01T00:00:00Z",
    )


@pytest.fixture
def api(monkeypatch):
    async def fake_db():
        yield AsyncMock()

    found = AsyncMock(return_value=device())
    monkeypatch.setattr(devices.device_service, "get_device", found)
    old = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = fake_db
    try:
        yield TestClient(app), found
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def person(role, tenant=None):
    tenant = tenant or uuid4()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(uuid4(), tenant, role)
    return f"/api/tenants/{tenant}/devices/{uuid4()}"


def states(response):
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"provider", "capabilities"}
    assert [set(item) for item in body["capabilities"]] == [{"id", "state", "reason"}] * len(EVERY)
    assert [item["id"] for item in body["capabilities"]] == EVERY
    for item in body["capabilities"]:
        assert item["state"] in STATES
        # A reason for every capability that cannot be used, and only for those.
        assert (item["reason"] is None) == (item["state"] == "supported"), item
        assert item["reason"] is None or 0 < len(item["reason"]) <= 120
    return {item["id"]: item["state"] for item in body["capabilities"]}


@pytest.mark.parametrize("row", CASES, ids=lambda row: row["provider"])
def test_each_provider(api, row):
    client, found = api
    found.return_value = device(row)
    response = client.get(person("super_admin") + "/capabilities")
    other = {"routeros": "supported", "unknown": "unknown"}.get(row["provider"], "unsupported")
    assert states(response) == dict.fromkeys(ANY_KIND, "supported") | dict.fromkeys(ROUTEROS, other)
    assert response.json()["provider"] == row["provider"]


def test_not_the_inventory_contracts_list(api):
    """Alerts are kept for every kind of device, whatever an adapter can fetch."""
    client, found = api
    row = next(row for row in CASES if row["provider"] == "proxmox")
    assert "alerts" not in row["capabilities"]
    found.return_value = device(row)
    assert states(client.get(person("viewer") + "/capabilities"))["alerts"] == "supported"


def test_answer_holds_nothing_else(api):
    client, found = api
    response = client.get(person("super_admin") + "/capabilities")
    states(response)
    text = response.text.lower()
    for word in ("192.0.2.10", "demo", "password", "credential", "profile", "8728", "tenant"):
        assert word not in text, word
    assert len(response.content) < 4096


@pytest.mark.parametrize(
    "role,denied",
    [
        ("viewer", {"terminal"}),
        ("operator", set()),
        ("tenant_admin", set()),
        ("super_admin", set()),
    ],
)
def test_a_persons_role(api, role, denied):
    client, found = api
    for row in CASES:
        found.return_value = device(row)
        got = states(client.get(person(role) + "/capabilities"))
        assert {name for name, state in got.items() if state == "denied"} == denied, row
        # Denial is told before anything about the device kind.
        assert all(got[name] != "denied" for name in set(EVERY) - denied)


def test_offline_device(api):
    client, found = api
    found.return_value = device(status="offline")
    got = states(client.get(person("operator") + "/capabilities"))
    assert {name for name, state in got.items() if state == "unavailable"} == {"configuration"}
    found.return_value = device(CASES[1], status="offline")
    assert "unavailable" not in states(client.get(person("operator") + "/capabilities")).values()


def test_refused_exactly_as_reading_the_device(api):
    client, found = api
    base = person("tenant_admin")
    for path in (f"/api/tenants/{uuid4()}/devices/{uuid4()}", base):
        # First another organization's path, then a device this organization cannot see.
        found.side_effect = HTTPException(404, "Device not found")
        read, asked = client.get(path), client.get(path + "/capabilities")
        assert asked.status_code == read.status_code and asked.json() == read.json()
        assert asked.status_code in (403, 404)
    assert found.await_count == 2  # never looked up for the other organization's path


@pytest.fixture
def key(monkeypatch):
    data = {"tenant_id": uuid4(), "user_id": uuid4(), "key_id": uuid4(), "scopes": []}
    monkeypatch.setattr(api_key_service, "validate_api_key", AsyncMock(return_value=data))
    monkeypatch.setattr(tenant_context, "set_tenant_context", AsyncMock())
    return data


def test_api_key(api, key):
    client, found = api
    headers = {"Authorization": "Bearer mktp_fixture"}
    path = f"/api/tenants/{key['tenant_id']}/devices/{uuid4()}/capabilities"
    key["scopes"] = sorted(api_key_service.ALLOWED_SCOPES - {"devices:read"})
    assert client.get(path, headers=headers).status_code == 403
    found.assert_not_awaited()
    key["scopes"] = ["devices:read"]
    got = states(client.get(path, headers=headers))
    held = {"terminal", "configuration", "backups", "firmware", "alerts"}
    assert {name for name, state in got.items() if state == "denied"} == held
    assert got["inventory"] == "supported"
    key["scopes"] = ["devices:read", "config:read", "alerts:read", "firmware:write"]
    got = states(client.get(path, headers=headers))
    assert got["configuration"] == got["backups"] == got["firmware"] == got["alerts"] == "supported"
    # No scope opens a terminal to a key.
    assert got["terminal"] == "denied"
    other = f"/api/tenants/{uuid4()}/devices/{uuid4()}/capabilities"
    assert client.get(other, headers=headers).status_code == 403


@pytest.mark.parametrize("row", CASES, ids=lambda row: row["provider"])
def test_the_routes_refuse_exactly_what_the_answer_calls_unsupported(api, row):
    client, found = api
    found.return_value = device(row)
    got = states(client.get(person("super_admin") + "/capabilities"))
    for name, what in (
        ("configuration", "the configuration editor"),
        ("backups", "backup and restore"),
        ("terminal", "a remote session"),
    ):
        if got[name] == "supported":
            device_capabilities.require(name, row["device_type"])
            continue
        with pytest.raises(HTTPException) as refused:
            device_capabilities.require(name, row["device_type"])
        assert refused.value.status_code == 409
        assert refused.value.detail == (
            f"This device is not a RouterOS device, so {what} is not available."
        )
