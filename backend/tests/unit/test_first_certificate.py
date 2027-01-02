"""The first connection must prove the certificate before the API can enroll a router."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.device import BulkDeviceAdd, DeviceCreate, DeviceUpdate
from app.services import device, device_probe

CERT = "af" * 32
KEY = "34" * 32
IP = "192.0.2.64"


def enrollment(**changes):
    values = dict(
        ip_address=IP,
        tls_mode="verify_first",
        expected_certificate_sha256=CERT,
        username="test-user",
        password="fixture",
    )
    return DeviceCreate(**{**values, **changes})


def test_enrollment_fingerprint_is_create_only():
    grouped = ":".join(["AF"] * 32)
    assert enrollment(expected_certificate_sha256=grouped).expected_certificate_sha256 == CERT
    assert enrollment().expected_certificate_sha256 == CERT
    with pytest.raises(ValidationError):
        DeviceUpdate(tls_mode="verify_first")
    with pytest.raises(ValidationError):
        BulkDeviceAdd(ip_address=IP, tls_mode="verify_first")


@pytest.mark.parametrize(
    "changes",
    [
        {"tls_mode": "plain"},
        {"tls_mode": "auto"},
        {"tls_mode": "insecure"},
        {"tls_mode": "portal_ca"},
        {"device_type": "snmp"},
        {"expected_certificate_sha256": None},
        {"expected_certificate_sha256": ""},
        {"expected_certificate_sha256": "af" * 31},
        {"expected_certificate_sha256": "gg" * 32},
        {"expected_certificate_sha256": "af:" + CERT[2:]},
    ],
)
def test_inconsistent_confirmation_requests_are_rejected(changes):
    with pytest.raises(ValidationError):
        enrollment(**changes)


async def check():
    return await device.validate_routeros_connectivity(
        IP,
        8728,
        8729,
        "test-user",
        "fixture",
        tls_mode="verify_first",
        expected_certificate_sha256=CERT,
    )


def successful_reply(**changes):
    return {
        "ok": True,
        "stage": "done",
        "reason": "ok",
        "tls_mode": "verify_first",
        "tls_cert_fingerprint": CERT,
        "tls_fingerprint": KEY,
        **changes,
    }


async def test_confirmed_request_and_reply_use_same_certificate(monkeypatch):
    message = SimpleNamespace(data=json.dumps(successful_reply()).encode())
    bus = SimpleNamespace(request=AsyncMock(return_value=message))
    monkeypatch.setattr(device_probe, "_get_nats", AsyncMock(return_value=bus))
    result = await check()
    subject, data = bus.request.await_args.args
    assert subject == "device.probe.routeros"
    assert json.loads(data)["expected_certificate_sha256"] == CERT
    assert json.loads(data)["tls_mode"] == "verify_first"
    assert device.probe_device_facts(result)["tls_pin_fingerprint"] == KEY


@pytest.mark.parametrize(
    "changes",
    [
        {"tls_fingerprint": None},
        {"tls_fingerprint": "abc"},
        {"tls_cert_fingerprint": None},
        {"tls_cert_fingerprint": KEY},
        {"tls_mode": "auto"},
        {"stage": "tcp"},
        {"reason": "unknown"},
        {"ok": "false"},
        {"error": "poller unavailable"},
    ],
)
async def test_confirmation_never_degrades_to_a_port_check(monkeypatch, changes):
    outcome = device_probe.ProbeOutcome.from_reply(successful_reply(**changes))
    monkeypatch.setattr(device_probe, "probe_new_device", AsyncMock(return_value=outcome))
    fallback = AsyncMock()
    monkeypatch.setattr(device, "_require_tcp_reachable", fallback)
    with pytest.raises(HTTPException) as ctx:
        await check()
    assert ctx.value.status_code == 503
    fallback.assert_not_awaited()


async def test_mismatch_does_not_recommend_bypassing_tls(monkeypatch):
    reply = device_probe.ProbeOutcome.from_reply(
        {
            "ok": False,
            "stage": "tls",
            "reason": "fingerprint_mismatch",
            "message": "The certificate did not match.",
            "suggested_tls_mode": "plain",
        }
    )
    monkeypatch.setattr(device_probe, "probe_new_device", AsyncMock(return_value=reply))
    with pytest.raises(HTTPException) as ctx:
        await check()
    assert ctx.value.status_code == 422
    assert ctx.value.detail == reply.message
