"""Carry the assigned SSH identity through upload, safe mode and recovery."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import asyncssh
import pytest

from app.services import backup_service, restore_service, safe_mode, template_service
from tests.unit.test_template_cleanup import push as push


@pytest.fixture
def login():
    key = asyncssh.generate_private_key("ssh-ed25519")
    return dict(username="router-backup", private_key=key.export_private_key().decode())


async def test_explicit_key_never_tries_the_polling_login(login, monkeypatch):
    device = SimpleNamespace(
        tenant_id=uuid.uuid4(),
        credential_profile_id=uuid.uuid4(),
        ssh_credential_profile_id=uuid.uuid4(),
        encrypted_credentials_transit="poll",
        encrypted_credentials=None,
    )
    session = AsyncMock()
    result = MagicMock()
    session.execute.return_value = result
    result.scalar_one_or_none.return_value = SimpleNamespace(
        credential_type="ssh_key",
        encrypted_credentials_transit="ssh",
        encrypted_credentials=None,
    )
    decrypt = AsyncMock(return_value=json.dumps({"type": "ssh_key", **login}))
    monkeypatch.setattr(backup_service, "decrypt_credentials_hybrid", decrypt)
    credentials = await backup_service._backup_credentials(session, device)
    assert credentials["username"] == login["username"]
    assert [call.args[0] for call in decrypt.await_args_list] == ["ssh"]
    result.scalar_one_or_none.return_value = None
    with pytest.raises(backup_service.BackupInputError):
        await backup_service._backup_credentials(session, device)
    decrypt.assert_awaited_once()
    result.scalar_one_or_none.return_value = SimpleNamespace(
        credential_type="ssh_key",
        encrypted_credentials_transit="invalid",
        encrypted_credentials=None,
    )
    decrypt.return_value = json.dumps({"type": "ssh_key", "username": "backup"})
    with pytest.raises(backup_service.BackupInputError, match="incomplete"):
        await backup_service._backup_credentials(session, device)


async def test_scheduler_cleanup_reuses_the_verified_target(monkeypatch, login):
    target = restore_service._Target(
        device_id="device",
        tenant_id="org",
        hostname="edge",
        ip="192.0.2.20",
        port=2201,
        password="",
        **login,
    )
    connect = MagicMock()
    conn = AsyncMock()
    conn.run.return_value = SimpleNamespace(stdout="old-push")
    connect.return_value.__aenter__.return_value = conn
    monkeypatch.setattr(restore_service.device_ssh, "connect", connect)
    assert await restore_service._remove_panic_scheduler(target, "old-push")
    options = connect.call_args.kwargs
    assert connect.call_args.args == ("device", target.ip)
    assert options["port"] == 2201 and options["username"] == login["username"]
    assert (
        options["client_keys"][0].get_fingerprint()
        == asyncssh.import_private_key(login["private_key"]).get_fingerprint()
    )
    assert conn.run.await_count == 2


@pytest.mark.parametrize("reachable", [False, True])
async def test_template_push_uses_the_same_key_on_every_connection(push, login, reachable):
    backup_service._resolve_ssh_credentials.return_value = login
    template_service._check_reachability.return_value = reachable
    await template_service._run_single_push(push.job)

    calls = push.connect.call_args_list
    assert [c.kwargs["username"] for c in calls] == [
        login["username"],
        login["username"] + "+ct",
    ]
    for call in calls:
        assert call.kwargs["password"] is None
        assert call.kwargs["agent_path"] is call.kwargs["config"] is None
        assert len(call.kwargs["client_keys"]) == 1
        assert (
            call.kwargs["client_keys"][0].get_fingerprint()
            == asyncssh.import_private_key(login["private_key"]).get_fingerprint()
        )
    assert (
        template_service._check_reachability.await_args.kwargs["private_key"]
        == login["private_key"]
    )
    if reachable:
        assert (
            backup_service.capture_export.await_args.kwargs["private_key"] == login["private_key"]
        )
    else:
        assert (
            template_service._settle_revert.await_args.kwargs["private_key"] == login["private_key"]
        )


async def test_fresh_connection_and_revert_checks_use_the_key(monkeypatch, login):
    connect = MagicMock()
    connect.return_value.__aenter__.return_value = AsyncMock()
    monkeypatch.setattr(safe_mode.device_ssh, "connect", connect)
    monkeypatch.setattr(template_service.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(template_service, "_update_job", AsyncMock())
    target = ("192.0.2.20", login["username"], "", 2201)
    await template_service._settle_revert(
        "job", "edge", target, "device", private_key=login["private_key"]
    )
    template_service._update_job.assert_awaited_once()
    assert template_service._update_job.await_args.kwargs["status"] == "reverted"
    options = connect.call_args.kwargs
    assert options["username"] == login["username"] and options["port"] == 2201
    assert options["agent_path"] is options["config"] is options["password"] is None
    assert (
        options["client_keys"][0].get_fingerprint()
        == asyncssh.import_private_key(login["private_key"]).get_fingerprint()
    )


async def test_restore_preview_fetches_the_live_export_with_the_assigned_key(login, monkeypatch):
    from app.routers import config_backups

    tenant, device_id = uuid.uuid4(), uuid.uuid4()
    session = AsyncMock()
    row = MagicMock()
    row.scalar_one_or_none.return_value = SimpleNamespace(
        id=device_id,
        tenant_id=tenant,
        ip_address="192.0.2.47",
        hostname="edge",
        ssh_port=2201,
    )
    session.execute.return_value = row
    current = AsyncMock(return_value="/system identity\nset name=lab\n")
    monkeypatch.setattr(config_backups.limiter, "enabled", False)
    monkeypatch.setattr(config_backups, "_check_tenant_access", AsyncMock())
    monkeypatch.setattr(config_backups, "_refuse_other_kinds", AsyncMock())
    monkeypatch.setattr(
        config_backups,
        "_read_backup",
        AsyncMock(return_value=b"/system identity\nset name=before\n"),
    )
    monkeypatch.setattr(backup_service, "_backup_credentials", AsyncMock(return_value=login))
    monkeypatch.setattr(backup_service, "capture_export", current)
    await config_backups.preview_restore(
        request=MagicMock(),
        tenant_id=tenant,
        device_id=device_id,
        body=config_backups.RestoreRequest(commit_sha="abc1234"),
        current_user=MagicMock(),
        db=session,
    )
    session.execute.assert_awaited_once()
    assert "devices.tenant_id =" in str(session.execute.await_args.args[0])
    options = current.await_args.kwargs
    assert options["port"] == 2201 and str(options["device_id"]) == str(device_id)
    assert options["private_key"] == login["private_key"]
    assert options["username"] == login["username"] and not options["password"]
