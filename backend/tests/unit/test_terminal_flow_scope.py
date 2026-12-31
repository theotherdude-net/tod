"""The bundled terminal may read top talkers, and gets that scope for that route only."""

import pytest

from .test_terminal_log_scope import scopes


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["viewer", "operator", "tenant_admin", "super_admin"])
async def test_flow_scope_only_on_the_flow_route(role):
    assert "flows:read" in await scopes(role, "GET", "flows/top")
    for other in ("devices", "alerts", "telemetry/events", "flows", "flows/top/x", "x/flows/top"):
        assert "flows:read" not in await scopes(role, "GET", other)
    # Stored logs stay on their own route.
    assert "logs:read" not in await scopes(role, "GET", "flows/top")
    assert await scopes(role, "POST", "flows/top") is None
