"""Editor audit rows under the real roles: no value stored, and no other organization reads them."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from unittest.mock import AsyncMock

from app.routers import config_editor
from app.routers.audit_logs import router as audit_router
from app.services import crypto

pytestmark = pytest.mark.integration

SECRET = "synthetic-editor-secret-7f3a"
PLAIN = "synthetic-plain-comment-91c2"
PROPERTIES = {"password": SECRET, "comment": PLAIN}
MASKED = {"password": "[redacted]", "comment": "[redacted]"}
COMMAND = f"/ppp/secret/add name=demo password={SECRET} comment={PLAIN}"


@pytest.mark.parametrize(
    "route,body,kept",
    [
        ("add", {"path": "/ppp/secret", "properties": PROPERTIES}, {"properties": MASKED}),
        (
            "set",
            {"path": "/ppp/secret", "entry_id": "*4", "properties": PROPERTIES},
            {"entry_id": "*4", "properties": MASKED},
        ),
        ("remove", {"path": "/ppp/secret", "entry_id": "*4"}, {"entry_id": "*4"}),
        ("execute", {"command": COMMAND}, {"command": "[redacted]"}),
    ],
)
async def test_row_keeps_names_only_and_stays_in_its_organization(
    route,
    body,
    kept,
    client,
    test_app,
    service_engine,
    admin_session,
    app_session_factory,
    auth_headers_factory,
    create_test_device,
    monkeypatch,
):
    async def keep(plaintext, tenant_id):
        # Reversible on purpose: a value that got this far would be in the stored row.
        return "vault:test:" + plaintext

    async def reveal(ciphertext, tenant_id):
        return ciphertext.removeprefix("vault:test:")

    monkeypatch.setattr(crypto, "encrypt_data_transit", keep)
    monkeypatch.setattr(crypto, "decrypt_data_transit", reveal)
    monkeypatch.setattr(
        "app.database.AdminAsyncSessionLocal",
        async_sessionmaker(service_engine, expire_on_commit=False),
    )
    done = AsyncMock(return_value={"success": True})
    for name in ("add_entry", "update_entry", "remove_entry", "execute_cli"):
        monkeypatch.setattr(config_editor.routeros_proxy, name, done)
    test_app.include_router(audit_router, prefix="/api")

    owner = await auth_headers_factory(admin_session, role="operator")
    other = await auth_headers_factory(admin_session, role="tenant_admin")
    device = await create_test_device(
        admin_session, tenant_id=uuid.UUID(owner["tenant_id"]), ip_address="192.0.2.21"
    )
    await admin_session.commit()

    response = await client.post(
        f"/api/tenants/{owner['tenant_id']}/devices/{device.id}/config-editor/{route}",
        json=body,
        headers=owner["headers"],
    )
    assert response.status_code == 200, response.text
    done.assert_awaited_once()

    rows = (
        await admin_session.execute(
            text("SELECT row_to_json(a)::text FROM audit_logs a WHERE device_id = :device"),
            {"device": device.id},
        )
    ).scalars()
    rows = list(rows)
    assert len(rows) == 1
    assert SECRET not in rows[0] and PLAIN not in rows[0]
    stored = json.loads(rows[0])
    assert stored["action"] == f"config_{route}" and stored["details"] == {}
    expected = ({"path": "/ppp/secret"} if route != "execute" else {}) | kept
    assert json.loads(stored["encrypted_details"].removeprefix("vault:test:")) == expected

    # The owning organization reads the entry back with the same content.
    listing = f"/api/tenants/{owner['tenant_id']}/audit-logs?device_id={device.id}"
    mine = await client.get(listing, headers=owner["headers"])
    assert mine.status_code == 200, mine.text
    assert [item["details"] for item in mine.json()["items"]] == [expected]
    assert SECRET not in mine.text and PLAIN not in mine.text
    export = await client.get(listing + "&format=csv", headers=owner["headers"])
    assert export.status_code == 200, export.text
    assert f"config_{route}" in export.text and str(owner["user_email"]) in export.text
    for name in kept.get("properties", {}):
        assert name in export.text
    assert SECRET not in export.text and PLAIN not in export.text
    assert (await client.get(listing + "&format=csv", headers=other["headers"])).status_code == 403

    # Another organization: refused on this path, and nothing under its own.
    assert (await client.get(listing, headers=other["headers"])).status_code == 403
    theirs = await client.get(
        f"/api/tenants/{other['tenant_id']}/audit-logs?device_id={device.id}",
        headers=other["headers"],
    )
    assert theirs.status_code == 200 and theirs.json()["items"] == []
    async with app_session_factory(other["tenant_id"]) as session:
        seen = await session.scalar(
            text("SELECT count(*) FROM audit_logs WHERE device_id = :device"),
            {"device": device.id},
        )
    assert seen == 0
    async with app_session_factory(owner["tenant_id"]) as session:
        seen = await session.scalar(
            text("SELECT count(*) FROM audit_logs WHERE device_id = :device"),
            {"device": device.id},
        )
    assert seen == 1
