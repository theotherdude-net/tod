"""Every route the bundled terminal's key can reach is on a list a person has read."""

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from fastapi.routing import iter_route_contexts

from app.main import app
from app.middleware.rbac import route_key_scopes
from app.services import terminal_keys

LIST = Path(__file__).parents[1] / "fixtures/terminal/reach.json"
ROLES = ("viewer", "operator", "tenant_admin", "super_admin")
TENANT = UUID(int=1)


async def granted(role, method, path):
    """The scopes the terminal's key is given for one request, or None when it is refused."""
    result = MagicMock()
    result.one_or_none.return_value = SimpleNamespace(
        user_id=UUID(int=2), tenant_id=TENANT, role=role
    )
    db = AsyncMock()
    db.execute.return_value = result
    session = MagicMock()
    session.return_value.__aenter__.return_value = db
    with patch.object(terminal_keys, "AdminAsyncSessionLocal", session):
        found = await terminal_keys.validate_terminal("t", method, path)
    return found and found["scopes"]


async def reach():
    """Each registered operation the key is admitted to, with the roles it is admitted for."""
    found = []
    for route in iter_route_contexts(app.router.routes):
        if getattr(route, "dependant", None) is None or not route.methods:
            continue
        required = route_key_scopes(route)
        # An identifier in a path is written as the terminal sends one.
        path = route.path.replace("{tenant_id}", str(TENANT))
        path = re.sub(r"\{[^}]+\}", str(UUID(int=3)), path)
        for method in sorted(route.methods):
            roles = []
            for role in ROLES:
                scopes = await granted(role, method, path)
                # A route with no scope of its own takes no key at all.
                if scopes is not None and required and required <= set(scopes):
                    roles.append(role)
            if roles:
                found.append(
                    dict(
                        method=method,
                        path=route.path,
                        scopes=sorted(required),
                        roles=roles,
                    )
                )
    return sorted(found, key=lambda r: (r["path"], r["method"]))


@pytest.mark.asyncio
async def test_the_terminal_key_reaches_the_listed_routes_and_no_other():
    listed = json.loads(LIST.read_text(encoding="utf-8"))["routes"]
    now = await reach()
    facts = [{k: r[k] for k in ("method", "path", "scopes", "roles")} for r in listed]
    added = [r for r in now if r not in facts]
    gone = [r for r in facts if r not in now]
    assert not added, f"Reachable and not on the list. Read each, then list it: {added}"
    assert not gone, f"Listed and no longer reachable. Remove each: {gone}"
    # Everything it reaches is its own organization's, and a write is one of the two alert actions.
    for r in now:
        assert r["path"].startswith("/api/tenants/{tenant_id}/"), r
        assert r["method"] == "GET" or r["path"].endswith(
            ("/search", "/acknowledge", "/silence")
        ), r
    assert all(r["since"] in ("9.16", "10.0") for r in listed)
