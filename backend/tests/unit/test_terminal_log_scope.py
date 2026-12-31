"""The bundled terminal may read stored logs, and gets that scope for that route only."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.services import terminal_keys


async def scopes(role, method, endpoint):
    tenant = uuid4()
    result = MagicMock()
    result.one_or_none.return_value = SimpleNamespace(user_id=uuid4(), tenant_id=tenant, role=role)
    db = AsyncMock()
    db.execute.return_value = result
    session = MagicMock()
    session.return_value.__aenter__.return_value = db
    with patch.object(terminal_keys, "AdminAsyncSessionLocal", session):
        found = await terminal_keys.validate_terminal(
            "t", method, f"/api/tenants/{tenant}/{endpoint}"
        )
    return found and found["scopes"]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["viewer", "operator", "tenant_admin", "super_admin"])
async def test_log_scope_only_on_the_log_route(role):
    assert "logs:read" in await scopes(role, "GET", "telemetry/events")
    for other in ("devices", "alerts", "telemetry/sources", "telemetry/events/x"):
        assert "logs:read" not in await scopes(role, "GET", other)
    assert await scopes(role, "POST", "telemetry/events") is None
