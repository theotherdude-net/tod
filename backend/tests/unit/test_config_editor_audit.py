"""Each editor route that writes an audit entry: names are kept, no value is stored."""

import json
from uuid import uuid4
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app import database
from app.database import get_db
from app.main import app
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers import config_editor
from app.services import crypto

SECRET = "synthetic-editor-secret-7f3a"
PLAIN = "synthetic-plain-comment-91c2"


@pytest.fixture
def editor(monkeypatch):
    """Drive the real routes and collect everything handed to storage for the entry."""
    tenant = uuid4()
    stored = []

    async def keep(plaintext, tenant_id):
        # Reversible on purpose: a value that got this far would be in the stored text.
        stored.append(plaintext)
        return "vault:test:" + plaintext

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, statement, params=None):
            stored.append(json.dumps(params or {}, default=str))

        async def commit(self):
            pass

    monkeypatch.setattr(crypto, "encrypt_data_transit", keep)
    monkeypatch.setattr(database, "AdminAsyncSessionLocal", Session)
    monkeypatch.setattr(config_editor, "_check_device_online", AsyncMock())
    monkeypatch.setattr(config_editor.limiter, "enabled", False)
    done = AsyncMock(return_value={"success": True})
    for name in ("add_entry", "update_entry", "remove_entry", "execute_cli"):
        monkeypatch.setattr(config_editor.routeros_proxy, name, done)

    async def fake_db():
        yield MagicMock(execute=AsyncMock())

    old = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = fake_db
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(uuid4(), tenant, "operator")
    base = f"/api/tenants/{tenant}/devices/{uuid4()}/config-editor/"
    try:
        yield TestClient(app), base, stored
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def entry(stored):
    """The decrypted payload of the one entry written, after a search of all of it."""
    whole = "\n".join(stored)
    assert "INSERT" not in whole and len(stored) == 3, stored  # payload, lock wait, row
    assert SECRET not in whole and PLAIN not in whole
    row = json.loads(stored[2])
    assert row["details"] == "{}" and row["encrypted_details"] == "vault:test:" + stored[0]
    return row["action"], json.loads(stored[0])


@pytest.mark.parametrize(
    "route,action,extra", [("add", "config_add", {}), ("set", "config_set", {"entry_id": "*4"})]
)
def test_property_names_are_kept_and_no_value_is(editor, route, action, extra):
    client, base, stored = editor
    body = {"path": "/ppp/secret", "properties": {"password": SECRET, "comment": PLAIN}} | extra
    response = client.post(base + route, json=body)
    assert response.status_code == 200, response.text
    assert entry(stored) == (
        action,
        {"path": "/ppp/secret", "properties": {"password": "[redacted]", "comment": "[redacted]"}}
        | extra,
    )


def test_remove_keeps_the_path_and_entry(editor):
    client, base, stored = editor
    response = client.post(base + "remove", json={"path": "/ppp/secret", "entry_id": "*4"})
    assert response.status_code == 200, response.text
    assert entry(stored) == ("config_remove", {"path": "/ppp/secret", "entry_id": "*4"})


def test_execute_keeps_no_command_text(editor):
    client, base, stored = editor
    command = f"/ppp/secret/add name=demo password={SECRET} comment={PLAIN}"
    response = client.post(base + "execute", json={"command": command})
    assert response.status_code == 200, response.text
    assert entry(stored) == ("config_execute", {"command": "[redacted]"})
