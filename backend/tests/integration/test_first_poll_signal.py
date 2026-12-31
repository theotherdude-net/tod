"""What tells a first successful poll apart from everything that happens before it.

Adding a router makes a live handshake, and a completed one saves the device as online.
That is not a poll. Only the poller's own report sets the time of last contact, so a
screen that says "first successful poll" needs both: online, and a time of last contact.
The connection test an operator runs by hand changes neither.
"""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.schemas.device import DeviceCreate
from app.services import device as device_service
from app.services import device_probe, nats_subscriber

pytestmark = pytest.mark.integration

HANDSHAKE = {"ok": True, "stage": "done", "reason": "ok", "identity": "edge-1"}
POLLED = "2026-12-24T20:15:00Z"


async def _row(session, device_id):
    return (
        await session.execute(
            text("SELECT status, last_seen FROM devices WHERE id = :id"), {"id": device_id}
        )
    ).one()


async def _report(session, device_id, tenant_id, status):
    """The poller's status report, written the way the API's subscriber writes it."""
    event = {
        "device_id": str(device_id),
        "tenant_id": str(tenant_id),
        "status": status,
        "last_seen": POLLED,
    }
    await nats_subscriber._write(session, SimpleNamespace(data=json.dumps(event).encode()))
    await session.commit()


@pytest.fixture
def sealed(monkeypatch):
    """Stands in for the encryption service, which the test stack does not run."""
    monkeypatch.setattr(
        device_service, "encrypt_credentials_transit", AsyncMock(return_value="vault:v1:fixture")
    )


@pytest.mark.parametrize("handshake_completed, saved_as", [(True, "online"), (False, "unknown")])
async def test_adding_a_router_never_sets_the_time_of_last_contact(
    admin_session, create_test_tenant, monkeypatch, sealed, handshake_completed, saved_as
):
    tenant = await create_test_tenant(admin_session)
    outcome = device_probe.ProbeOutcome.from_reply(HANDSHAKE)
    outcome.probe_available = handshake_completed
    monkeypatch.setattr(
        device_service, "validate_routeros_connectivity", AsyncMock(return_value=outcome)
    )

    made = await device_service.create_device(
        admin_session,
        tenant.id,
        DeviceCreate(ip_address="192.0.2.21", username="example-user", password="example-pass"),
        b"x" * 32,
    )
    await admin_session.commit()

    status, last_seen = await _row(admin_session, made.id)
    # The handshake made while adding marks the router online before any poll has run.
    assert status == saved_as
    assert last_seen is None
    assert made.last_seen is None


async def test_adding_an_snmp_device_sets_neither(admin_session, create_test_tenant, sealed):
    tenant = await create_test_tenant(admin_session)

    made = await device_service.create_device(
        admin_session,
        tenant.id,
        DeviceCreate(
            ip_address="192.0.2.22",
            device_type="snmp",
            snmp_version="v2c",
            community="example-community",
        ),
        b"x" * 32,
    )
    await admin_session.commit()

    assert tuple(await _row(admin_session, made.id)) == ("unknown", None)


async def test_a_handshake_when_added_then_a_failed_poll_is_not_online_with_a_time(
    admin_session, create_test_tenant, monkeypatch, sealed
):
    """The pair a screen reads as a first successful poll cannot come from a poll that failed."""
    from app.services import alert_evaluator

    monkeypatch.setattr(alert_evaluator, "evaluate_offline", AsyncMock())
    tenant = await create_test_tenant(admin_session)
    monkeypatch.setattr(
        device_service,
        "validate_routeros_connectivity",
        AsyncMock(return_value=device_probe.ProbeOutcome.from_reply(HANDSHAKE)),
    )
    made = await device_service.create_device(
        admin_session,
        tenant.id,
        DeviceCreate(ip_address="192.0.2.23", username="example-user", password="example-pass"),
        b"x" * 32,
    )
    await admin_session.commit()
    assert tuple(await _row(admin_session, made.id)) == ("online", None)

    await _report(admin_session, made.id, tenant.id, "offline")

    status, last_seen = await _row(admin_session, made.id)
    assert status == "offline"
    assert last_seen is not None


@pytest.mark.parametrize("reported", ["online", "offline"])
async def test_only_the_pollers_report_sets_the_time_of_last_contact(
    admin_session, create_test_tenant, create_test_device, monkeypatch, reported
):
    from app.services import alert_evaluator

    for name in ("evaluate_offline", "evaluate_online"):
        monkeypatch.setattr(alert_evaluator, name, AsyncMock())
    tenant = await create_test_tenant(admin_session)
    device = await create_test_device(admin_session, tenant.id, status="unknown")
    await admin_session.commit()
    assert tuple(await _row(admin_session, device.id)) == ("unknown", None)

    await _report(admin_session, device.id, tenant.id, reported)

    status, last_seen = await _row(admin_session, device.id)
    assert status == reported
    # A failed poll writes the time too: it is when the poller last tried, whatever it found.
    assert last_seen is not None and last_seen.isoformat().startswith("2026-12-24T20:15:00")


async def test_the_connection_test_changes_neither_and_is_refused_to_others(
    client, auth_headers_factory, admin_session, create_test_device, monkeypatch
):
    operator = await auth_headers_factory(admin_session, role="operator")
    tenant_id = uuid.UUID(operator["tenant_id"])
    viewer = await auth_headers_factory(admin_session, role="viewer", existing_tenant_id=tenant_id)
    outsider = await auth_headers_factory(admin_session, role="operator")
    device = await create_test_device(admin_session, tenant_id, status="unknown")
    await admin_session.commit()
    probe = AsyncMock(return_value=device_probe.ProbeOutcome.from_reply(HANDSHAKE))
    monkeypatch.setattr(device_probe, "probe_stored_device", probe)
    path = f"/api/tenants/{tenant_id}/devices/{device.id}/test-connection"

    assert (await client.post(path, headers=viewer["headers"])).status_code == 403
    assert (await client.post(path, headers=outsider["headers"])).status_code in (403, 404)
    own_path = f"/api/tenants/{outsider['tenant_id']}/devices/{device.id}/test-connection"
    assert (await client.post(own_path, headers=outsider["headers"])).status_code == 404
    assert (await client.post(path)).status_code == 401
    probe.assert_not_awaited()

    answer = await client.post(path, headers=operator["headers"])

    assert answer.status_code == 200, answer.text
    assert answer.json()["ok"] is True and answer.json()["reason"] == "ok"
    probe.assert_awaited_once_with(str(device.id))
    assert tuple(await _row(admin_session, device.id)) == ("unknown", None)


async def test_the_connection_test_is_not_offered_for_snmp(
    client, auth_headers_factory, admin_session, create_test_device, monkeypatch
):
    operator = await auth_headers_factory(admin_session, role="operator")
    device = await create_test_device(
        admin_session, uuid.UUID(operator["tenant_id"]), status="unknown"
    )
    await admin_session.execute(
        text("UPDATE devices SET device_type = 'snmp' WHERE id = :id"), {"id": device.id}
    )
    await admin_session.commit()
    probe = AsyncMock()
    monkeypatch.setattr(device_probe, "probe_stored_device", probe)

    answer = await client.post(
        f"/api/tenants/{operator['tenant_id']}/devices/{device.id}/test-connection",
        headers=operator["headers"],
    )

    assert answer.status_code == 400
    probe.assert_not_awaited()
