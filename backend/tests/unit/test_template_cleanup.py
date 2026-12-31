"""A template is temporary even if RouterOS rejects it or the upload fails."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.services import backup_service, crypto, push_tracker, restore_service, template_service
from app.services.safe_mode import SafeModeImportError
from tests.test_template_push_tracking import _ConnectResult, _async_cm

SCRIPT = "portal-template.rsc"
REMOVE = f"/file remove {SCRIPT}"
PRIVATE = "synthetic-template-detail"


@pytest.fixture
def push(monkeypatch):
    device = uuid4()
    job = str(uuid4())
    row = (job, device, uuid4(), PRIVATE, "192.0.2.5", "example", b"x", None, None, None, 22)
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.fetchone.return_value = row
    monkeypatch.setattr(template_service, "AdminAsyncSessionLocal", lambda: _async_cm(db))
    monkeypatch.setattr(backup_service, "_resolve_ssh_credentials", AsyncMock(return_value={}))
    monkeypatch.setattr(
        backup_service, "run_backup", AsyncMock(return_value={"commit_sha": "a" * 40})
    )
    save = AsyncMock(return_value="portal-pre-push-aaaaaaaa.backup")
    monkeypatch.setattr(restore_service, "save_pre_push_backup", save)
    monkeypatch.setattr(
        backup_service, "capture_export", AsyncMock(return_value="/system identity\nset name=after")
    )
    monkeypatch.setattr(
        backup_service,
        "read_backup_file",
        AsyncMock(return_value=b"/system identity\nset name=before"),
    )
    monkeypatch.setattr(crypto, "encrypt_data_transit", AsyncMock(return_value="sealed"))

    upload = MagicMock(run=AsyncMock())
    retry = MagicMock(run=AsyncMock())
    file = MagicMock(write=AsyncMock())
    sftp = MagicMock()
    sftp.open.return_value = _async_cm(file)
    upload.start_sftp_client.return_value = _async_cm(sftp)
    connect = MagicMock(side_effect=[_ConnectResult(c) for c in (upload, MagicMock(), retry)])
    monkeypatch.setattr(template_service.device_ssh, "connect", connect)
    session = MagicMock(import_rsc=AsyncMock(), commit=AsyncMock())
    safe = _async_cm(session)
    monkeypatch.setattr(template_service, "SafeModeSession", lambda _: safe)
    monkeypatch.setattr(template_service.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(template_service, "_check_reachability", AsyncMock(return_value=True))
    monkeypatch.setattr(template_service, "_settle_revert", AsyncMock())
    monkeypatch.setattr(template_service, "_update_job", AsyncMock())
    monkeypatch.setattr(push_tracker, "record_push", AsyncMock())
    return SimpleNamespace(
        job=job,
        device=str(device),
        save=save,
        upload=upload,
        retry=retry,
        safe=safe,
        sftp=sftp,
        file=file,
        connect=connect,
        session=session,
    )


def _removed(conn):
    conn.run.assert_awaited_once()
    call = conn.run.await_args
    assert call.args == (REMOVE,)
    assert call.kwargs["check"] is True
    assert 0 < call.kwargs["timeout"] <= 10


async def test_rejected_import_removes_script_and_explains_the_undo(push, caplog):
    push.session.import_rsc.side_effect = SafeModeImportError(PRIVATE)
    await template_service._run_single_push(push.job)
    push.save.assert_awaited_once()
    push.sftp.open.assert_called_once_with(SCRIPT, "wb")
    push.file.write.assert_awaited_once_with(PRIVATE.encode())
    _removed(push.upload)
    push.session.commit.assert_not_awaited()
    push_tracker.record_push.assert_not_awaited()
    result = template_service._update_job.await_args.kwargs
    assert result["status"] == "failed"
    assert "Safe Mode" in result["error_message"]
    assert "before retrying" in result["error_message"]
    assert PRIVATE not in str(result) + caplog.text


@pytest.mark.parametrize("step", ["write", "enter", "cancel"])
async def test_interrupted_push_cleans_up_the_file_it_opened(push, step):
    if step == "cancel":
        push.session.import_rsc.side_effect = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            await template_service._run_single_push(push.job)
    else:
        failure = push.file.write if step == "write" else push.safe.__aenter__
        failure.side_effect = OSError(PRIVATE)
        await template_service._run_single_push(push.job)
        assert template_service._update_job.await_args.kwargs["status"] == "failed"
    _removed(push.upload)
    push_tracker.record_push.assert_not_awaited()


@pytest.mark.parametrize("step", ["backup", "open"])
async def test_no_file_removed_before_this_push_opens_it(push, step):
    failure = push.save if step == "backup" else push.sftp.open
    failure.side_effect = OSError(PRIVATE)
    await template_service._run_single_push(push.job)
    push.upload.run.assert_not_awaited()
    push.retry.run.assert_not_awaited()
    push.file.write.assert_not_awaited()
    assert template_service._update_job.await_args.kwargs["status"] == "failed"


async def test_lost_reachability_keeps_the_existing_undo_check(push):
    template_service._check_reachability.return_value = False
    await template_service._run_single_push(push.job)
    _removed(push.upload)
    template_service._settle_revert.assert_awaited_once()
    push.session.commit.assert_not_awaited()
    push_tracker.record_push.assert_not_awaited()


async def test_cleanup_retries_once_on_a_pinned_connection_to_the_same_device(push):
    push.upload.run.side_effect = TimeoutError()
    await template_service._run_single_push(push.job)
    _removed(push.upload)
    _removed(push.retry)
    first, _, last = push.connect.call_args_list
    assert first.args == last.args == (push.device, "192.0.2.5")
    assert first.kwargs["username"] == last.kwargs["username"]
    assert first.kwargs["port"] == last.kwargs["port"]
    push_tracker.record_push.assert_awaited_once()
    assert template_service._update_job.await_args.kwargs["status"] == "committed"
    assert template_service._update_job.await_args.kwargs["export_diff"] == "sealed"


@pytest.mark.parametrize("status", ["failed", "committed"])
async def test_cleanup_failure_does_not_mask_the_push_outcome(push, caplog, status):
    if status == "failed":
        push.session.import_rsc.side_effect = SafeModeImportError(PRIVATE)
    push.upload.run.side_effect = ConnectionError(PRIVATE)
    push.retry.run.side_effect = ConnectionError(PRIVATE)
    await template_service._run_single_push(push.job)
    _removed(push.upload)
    _removed(push.retry)
    assert push.connect.call_count == 3
    result = template_service._update_job.await_args.kwargs
    assert result["status"] == status
    assert push_tracker.record_push.await_count == (status == "committed")
    assert SCRIPT in caplog.text
    assert PRIVATE not in str(result) + caplog.text
