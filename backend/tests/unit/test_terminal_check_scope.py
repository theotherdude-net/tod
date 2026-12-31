"""The bundled terminal reads checks and link health with the two scopes it always had."""

from uuid import uuid4

import pytest

from .test_terminal_log_scope import scopes

BASE = ["devices:read", "alerts:read"]
READS = (
    "checks",
    "checks/places",
    f"checks/{uuid4()}/results",
    f"devices/{uuid4()}/link-health",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["viewer", "operator", "tenant_admin", "super_admin"])
async def test_checks_and_link_health_are_read_with_no_new_scope_and_never_written(
    role,
):
    for endpoint in READS:
        # Exactly the two base scopes: reading a check gives no other scope a ride.
        assert await scopes(role, "GET", endpoint) == BASE
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert await scopes(role, method, endpoint) is None
    # Nothing is run on demand, whatever the route would be called.
    for endpoint in ("checks", f"checks/{uuid4()}", f"checks/{uuid4()}/run"):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert await scopes(role, method, endpoint) is None
