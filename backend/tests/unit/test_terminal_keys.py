from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import HTTPException

from app.middleware.tenant_context import CurrentUser
from app.routers.terminal_keys import owner
from app.services import terminal_keys as keys


def test_bare_key_only(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "ROOT", tmp_path)
    public = (
        Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH)
        .decode()
    )
    canonical, fp = keys.parse_public_key(public + " unused comment")
    assert canonical == public
    for bad in [
        "malformed",
        "ssh-ed25519 invalid",
        'command="anything" ' + public,
        public + "\n" + public,
    ]:
        with pytest.raises(ValueError):
            keys.parse_public_key(bad)
    kid = uuid4()
    keys.publish(kid, uuid4(), canonical, fp, "fixture", False)
    assert (tmp_path / str(kid)).stat().st_mode & 0o777 == 0o600
    auth = keys.public_path(fp).read_text()
    assert auth.startswith('restrict,pty,command="') and auth.endswith(public + "\n")
    assert "fixture" not in auth and "--allow-alert-actions" not in auth


@pytest.mark.asyncio
async def test_user_only():
    tenant = uuid4()
    for role, target in [("api_key", tenant), ("viewer", uuid4())]:
        with pytest.raises(HTTPException) as error:
            await owner(target, CurrentUser(uuid4(), tenant, role), AsyncMock())
        assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_current_role_limits_terminal(monkeypatch):
    row = SimpleNamespace(role="operator", tenant_id=uuid4(), user_id=uuid4())
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(one_or_none=lambda: row)
    manager = AsyncMock()
    manager.__aenter__.return_value = session
    monkeypatch.setattr(keys, "AdminAsyncSessionLocal", lambda: manager)
    base = f"/api/tenants/{row.tenant_id}/"
    ack = base + f"alerts/{uuid4()}/acknowledge"
    assert "alerts:write" in (await keys.validate_terminal("test", "POST", ack))["scopes"]
    assert not await keys.validate_terminal("test", "POST", base + "alert-rules")
    assert not await keys.validate_terminal("test", "GET", f"/api/tenants/{uuid4()}/templates")
    row.role = "viewer"
    assert not await keys.validate_terminal("test", "POST", ack)
    assert (
        "config:read"
        not in (await keys.validate_terminal("test", "GET", base + "templates"))["scopes"]
    )
