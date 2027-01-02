"""Shared logs identify the operation without copying the tenant's input."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import audit_logs, config_backups, templates
from app.services import crypto, device, device_probe


@pytest.fixture
def caller():
    tenant = uuid4()
    db = AsyncMock()
    db.scalar.return_value = "routeros"
    db.add = MagicMock()
    return dict(
        request=None,
        tenant_id=tenant,
        current_user=SimpleNamespace(tenant_id=tenant, is_super_admin=False),
        db=db,
    )


async def test_audit_fallback_omits_exception_payload_and_tenant(monkeypatch, caplog):
    failure = AsyncMock(side_effect=ValueError("private provider response"))
    monkeypatch.setattr(crypto, "decrypt_data_transit", failure)
    tenant = str(uuid4())
    prior = {"operation": "update"}
    assert await audit_logs._decrypt_audit_details("sealed", prior, tenant) == prior
    failure.assert_awaited_once_with("sealed", tenant)
    assert "ValueError" in caplog.text
    assert tenant not in caplog.text and "private provider response" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


async def test_template_reports_only_missing_count(caplog, caller):
    body = templates.TemplateCreateRequest(
        name="Private label", content="{{ private_site }} {{ branch_name }}"
    )
    # Stop after the warning without invoking the database.
    caller["db"].flush.side_effect = RuntimeError("stop")
    with pytest.raises(RuntimeError, match="stop"):
        await templates.create_template.__wrapped__(body=body, **caller)
    assert "undeclared variables" in caplog.text and "2" in caplog.messages[-1]
    assert all(text not in caplog.text for text in (body.name, "private_site", "branch_name"))
    assert caller["db"].add.call_args.args[0].name == body.name


@pytest.mark.parametrize(
    ("endpoint", "operation"),
    [
        ("trigger_backup", "run_backup"),
        ("create_checkpoint", "run_backup"),
        ("restore_config_endpoint", "restore_config"),
        ("emergency_rollback", "rollback_to_pre_push"),
    ],
)
async def test_backup_errors_omit_tenant_and_submitted_reference(
    monkeypatch, caplog, caller, endpoint, operation
):
    source = config_backups.backup_service
    submitted = "1a2b" * 10
    if operation == "restore_config":
        source = config_backups.restore_service
        caller["body"] = config_backups.RestoreRequest(commit_sha=submitted)
    if operation == "rollback_to_pre_push":
        source = config_backups.restore_service
        previous = MagicMock()
        previous.scalar_one_or_none.return_value = SimpleNamespace(commit_sha=submitted)
        caller["db"].execute.return_value = previous
        monkeypatch.setattr(source, "raise_restore_alert", AsyncMock())
    failure = AsyncMock(side_effect=RuntimeError("private provider response"))
    monkeypatch.setattr(source, operation, failure)
    target = uuid4()
    with pytest.raises(HTTPException) as exc:
        await getattr(config_backups, endpoint).__wrapped__(device_id=target, **caller)
    assert exc.value.status_code == 502
    assert failure.await_args.kwargs["tenant_id"] == str(caller["tenant_id"])
    if operation == "rollback_to_pre_push":
        source.raise_restore_alert.assert_awaited_once()
    assert "RuntimeError" in caplog.text and str(target) in caplog.text
    assert all(
        text not in caplog.text
        for text in (submitted, "private provider response", str(caller["tenant_id"]))
    )


@pytest.mark.parametrize("credentials", [None, ("operator", "fixture")])
async def test_probe_fallback_omits_submitted_addresses(monkeypatch, caplog, credentials):
    monkeypatch.setattr(
        device_probe,
        "probe_new_device",
        AsyncMock(return_value=device_probe.ProbeOutcome.unavailable("offline")),
    )
    monkeypatch.setattr(device, "_tcp_reachable", AsyncMock(return_value=True))
    address = "192.0.2.40"
    result = await device.evaluate_bulk_routeros_device(address, 8728, 8729, "auto", credentials)
    assert not result.verified and result.rejection is None
    assert "TCP" in caplog.text and address not in caplog.text


async def test_single_probe_fallback_identifies_the_action_only(monkeypatch, caplog):
    outcome = device_probe.ProbeOutcome.unavailable("offline")
    monkeypatch.setattr(device_probe, "probe_new_device", AsyncMock(return_value=outcome))
    reachability = AsyncMock()
    monkeypatch.setattr(device, "_require_tcp_reachable", reachability)
    address = "192.0.2.41"
    result = await device.validate_routeros_connectivity(address, 8728, 8729, "operator", "fixture")
    reachability.assert_awaited_once_with(address, 8728, 8729)
    assert not result.probe_available
    assert "TCP" in caplog.text and address not in caplog.text
