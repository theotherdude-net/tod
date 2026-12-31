"""SNMP template tests keep the device destination boundary before sending a probe."""

import json
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.routers import snmp_profiles
from app.schemas.snmp_profile import ProfileTestRequest
from app.services import device


TENANT = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
OTHER_TENANT = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
PROFILE = uuid.UUID("00000000-0000-4000-8000-0000000000c1")


@pytest.fixture
def profile_test(monkeypatch):
    db = MagicMock()
    result = MagicMock()
    result.mappings.return_value.first.return_value = {
        "id": PROFILE,
        "sys_object_id": "1.3.6.1.4.1.1",
    }
    db.execute = AsyncMock(return_value=result)
    db.scalar = AsyncMock(return_value=None)
    monkeypatch.setattr(snmp_profiles, "_check_tenant_access", AsyncMock())
    discover = AsyncMock(return_value={"sys_object_id": "1.3.6.1.4.1.1"})
    monkeypatch.setattr(snmp_profiles.snmp_proxy, "snmp_discover", discover)

    async def run(address):
        return await snmp_profiles.test_profile(
            TENANT,
            PROFILE,
            ProfileTestRequest(ip_address=address, snmp_version="v2c", community="example"),
            current_user=object(),
            db=db,
        )

    return run, discover


@pytest.mark.parametrize("address", ["203.0.113.8", "::ffff:203.0.113.8"])
async def test_profile_test_refuses_operator_reserved_address(monkeypatch, profile_test, address):
    monkeypatch.setenv("TOD_DEVICE_DENY_CIDRS", "203.0.113.0/24")
    monkeypatch.delenv("TOD_VPN_SITE_ROUTES", raising=False)
    run, discover = profile_test

    with pytest.raises(HTTPException) as refused:
        await run(address)

    assert refused.value.status_code == 403
    discover.assert_not_awaited()


async def test_profile_test_refuses_another_tenants_site(monkeypatch, profile_test):
    monkeypatch.delenv("TOD_DEVICE_DENY_CIDRS", raising=False)
    monkeypatch.setenv("TOD_VPN_SITE_ROUTES", json.dumps({str(OTHER_TENANT): ["198.51.100.0/24"]}))
    run, discover = profile_test

    with pytest.raises(HTTPException) as refused:
        await run("198.51.100.8")

    assert refused.value.status_code == 403
    discover.assert_not_awaited()


async def test_profile_test_refuses_unowned_tunnel_address(monkeypatch, profile_test):
    monkeypatch.delenv("TOD_DEVICE_DENY_CIDRS", raising=False)
    monkeypatch.delenv("TOD_VPN_SITE_ROUTES", raising=False)
    run, discover = profile_test

    with pytest.raises(HTTPException) as refused:
        await run("10.10.2.8")

    assert refused.value.status_code == 403
    discover.assert_not_awaited()


async def test_profile_test_fails_closed_on_unreadable_deny_list(monkeypatch, profile_test):
    monkeypatch.setattr(device, "_unreadable_deny_list", None)
    monkeypatch.setenv("TOD_DEVICE_DENY_CIDRS", "not-a-network")
    monkeypatch.delenv("TOD_VPN_SITE_ROUTES", raising=False)
    run, discover = profile_test

    with pytest.raises(HTTPException) as refused:
        await run("192.0.2.8")

    assert refused.value.status_code == 503
    discover.assert_not_awaited()


async def test_profile_test_keeps_allowed_target(monkeypatch, profile_test):
    monkeypatch.setenv("TOD_DEVICE_DENY_CIDRS", "203.0.113.0/24")
    monkeypatch.delenv("TOD_VPN_SITE_ROUTES", raising=False)
    run, discover = profile_test

    response = await run("192.0.2.8")

    assert response.success is True
    discover.assert_awaited_once()
