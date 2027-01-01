"""Read the job rows used by the workers. Stop before any router or package access."""

import json
from unittest.mock import AsyncMock, MagicMock

import asyncssh
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.config_template import TemplatePushJob
from app.models.credential_profile import CredentialProfile
from app.models.firmware import FirmwareUpgradeJob
from app.services import (
    backup_service,
    crypto,
    device_ssh,
    restore_service,
    template_service,
    upgrade_service,
)


@pytest.mark.integration
async def test_device_ssh_profile_is_used_by_restore_template_and_firmware(
    admin_engine,
    admin_session,
    create_test_tenant,
    create_test_device,
    monkeypatch,
):
    tenant = await create_test_tenant(admin_session)
    device = await create_test_device(admin_session, tenant.id, ip_address="198.51.100.24")
    poll = CredentialProfile(
        tenant_id=tenant.id,
        name="API",
        credential_type="routeros",
        encrypted_credentials_transit="shared",
    )
    ssh = CredentialProfile(
        tenant_id=tenant.id,
        name="SSH",
        credential_type="ssh_key",
        encrypted_credentials_transit="dedicated",
    )
    template = TemplatePushJob(
        tenant_id=tenant.id,
        device_id=device.id,
        rendered_content="/system identity print",
    )
    firmware = FirmwareUpgradeJob(
        tenant_id=tenant.id,
        device_id=device.id,
        target_version="7.20.1",
        architecture="arm64",
        channel="stable",
    )
    admin_session.add_all([poll, ssh, template, firmware])
    await admin_session.flush()
    device.credential_profile_id = poll.id
    device.ssh_credential_profile_id = ssh.id
    device.ssh_port = 2222
    device.encrypted_credentials_transit = "local"
    await admin_session.commit()

    key = asyncssh.generate_private_key("ssh-ed25519")
    private = key.export_private_key().decode()

    async def decrypt(ciphertext, legacy, owner, _):
        assert owner == str(tenant.id)
        assert ciphertext == "dedicated" and legacy is None
        return json.dumps({"type": "ssh_key", "username": "backup-user", "private_key": private})

    for module in (backup_service, crypto):
        monkeypatch.setattr(module, "decrypt_credentials_hybrid", decrypt)
    for worker in (template_service, upgrade_service):
        monkeypatch.setattr(worker, "AdminAsyncSessionLocal", async_sessionmaker(admin_engine))
        monkeypatch.setattr(worker, "_update_job", AsyncMock(return_value=True))
    monkeypatch.setattr(upgrade_service, "_publish_upgrade_progress", AsyncMock())
    monkeypatch.setattr(
        backup_service, "run_backup", AsyncMock(return_value={"commit_sha": "a" * 40})
    )
    connect = MagicMock(side_effect=RuntimeError("stop before SSH"))
    inspect = AsyncMock(side_effect=RuntimeError("stop before package check"))
    monkeypatch.setattr(device_ssh, "connect", connect)
    monkeypatch.setattr(upgrade_service, "_get_installed_packages", inspect)

    _, target = await restore_service._load_target(admin_session, str(device.id), str(tenant.id))
    assert target.username == "backup-user" and target.port == 2222
    assert target.private_key == private and not target.password

    await template_service._run_single_push(str(template.id))
    connect.assert_called_once()
    options = connect.call_args.kwargs
    assert options["port"] == 2222 and options["username"] == "backup-user"
    assert options["client_keys"][0].get_fingerprint() == key.get_fingerprint()
    assert options["agent_path"] is options["config"] is options["password"] is None

    await upgrade_service._run_upgrade(str(firmware.id))
    inspect.assert_awaited_once_with(
        device.ip_address,
        "backup-user",
        "",
        port=2222,
        private_key=private,
        device_id=str(device.id),
    )

    # A queued job must re-read the device's current choices. Once the
    # dedicated key is removed both workers may use the original login.
    device.ssh_credential_profile_id = None
    await admin_session.commit()
    resolve = AsyncMock(side_effect=RuntimeError("stop before decryption"))
    for module in (backup_service, upgrade_service):
        monkeypatch.setattr(module, "_resolve_ssh_credentials", resolve)
    await template_service._run_single_push(str(template.id))
    await upgrade_service._run_upgrade(str(firmware.id))
    assert [call.args for call in resolve.await_args_list] == [
        ("local", None, "shared", None, str(tenant.id)),
    ] * 2
    connect.assert_called_once()
    inspect.assert_awaited_once()
