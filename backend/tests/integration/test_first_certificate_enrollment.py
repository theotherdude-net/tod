"""Enrollment stores the pinned key and Auto mode in one audited transaction."""

import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.routers import devices
from app.services import device, device_probe

pytestmark = pytest.mark.integration
CERT = "ca" * 32
KEY = "a2" * 32


@pytest.fixture
async def setup(admin_session, auth_headers_factory, monkeypatch):
    owner = await auth_headers_factory(admin_session)
    tenant = owner["tenant_id"]
    profile = await admin_session.scalar(
        text("""
        INSERT INTO credential_profiles (tenant_id,name,credential_type,encrypted_credentials_transit)
        VALUES (:tenant,'Polling','routeros','sealed') RETURNING id
    """),
        {"tenant": tenant},
    )
    await admin_session.commit()
    body = {
        "ip_address": "192.0.2.37",
        "credential_profile_id": str(profile),
        "tls_mode": "verify_first",
        "expected_certificate_sha256": CERT,
    }
    monkeypatch.setattr(
        device,
        "decrypt_credentials_hybrid",
        AsyncMock(return_value=json.dumps({"username": "operator", "password": "fixture"})),
    )
    monkeypatch.setattr(device, "_require_tcp_reachable", AsyncMock())
    outcome = device_probe.ProbeOutcome.from_reply(
        {
            "ok": True,
            "stage": "done",
            "reason": "ok",
            "tls_mode": "verify_first",
            "tls_fingerprint": KEY,
            "tls_cert_fingerprint": CERT,
            "identity": "Branch",
        }
    )
    monkeypatch.setattr(device_probe, "probe_new_device", AsyncMock(return_value=outcome))
    monkeypatch.setattr(devices, "log_action", AsyncMock())
    return f"/api/tenants/{tenant}/devices", owner["headers"], body


async def test_verified_profile_enrollment_returns_to_auto(client, setup):
    url, headers, body = setup
    response = await client.post(url, headers=headers, json=body)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["tls_mode"] == "auto" and data["tls_pin_fingerprint"] == KEY
    assert data["tls_pin_first_seen"] and data["status"] == "online"
    assert "expected_certificate_sha256" not in data
    assert device_probe.probe_new_device.await_args.kwargs["expected_certificate_sha256"] == CERT
    devices.log_action.assert_awaited_once()
    audit = devices.log_action.await_args.kwargs
    assert audit["details"]["certificate_verified"] is True
    assert audit["required"] and audit["transactional"]
    assert CERT not in json.dumps(audit["details"])


@pytest.mark.parametrize("failure", ["credentials", "audit", "poller"])
async def test_unconfirmed_devices_are_not_created(client, setup, admin_session, failure):
    url, headers, body = setup
    if failure == "credentials":
        device.decrypt_credentials_hybrid.return_value = "{}"
    elif failure == "audit":
        devices.log_action.side_effect = RuntimeError("audit unavailable")
    else:
        device_probe.probe_new_device.return_value = device_probe.ProbeOutcome.unavailable(
            "offline"
        )
    response = await client.post(url, headers=headers, json=body)
    assert response.status_code == 503, response.text
    device._require_tcp_reachable.assert_not_awaited()
    if failure == "credentials":
        device_probe.probe_new_device.assert_not_awaited()
    assert not await admin_session.scalar(
        text("""
        SELECT count(*) FROM devices WHERE ip_address='192.0.2.37' AND credential_profile_id=:profile
    """),
        {"profile": body["credential_profile_id"]},
    )
