from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.routers import device_logs


@pytest.mark.asyncio
async def test_latest_matching_logs(monkeypatch):
    for check in ("_check_tenant_access", "_check_device_exists"):
        monkeypatch.setattr(device_logs, check, AsyncMock())
    rows = [
        {"topics": "system,info", "message": message}
        for message in ("start 1", "START 2", "start 3", "unrelated")
    ]
    rows.append({"topics": "other", "message": "start 4"})
    command = AsyncMock(return_value={"success": True, "data": rows})
    monkeypatch.setattr(device_logs.routeros_proxy, "execute_command", command)
    device = uuid4()
    result = await device_logs.get_device_logs(uuid4(), device, 2, "info", "Start", None, None)
    command.assert_awaited_once_with(
        str(device), "/log/print", args=["=.proplist=time,topics,message"], timeout=15.0
    )
    assert result.count == 2
    assert [entry.message for entry in result.logs] == ["start 3", "START 2"]
