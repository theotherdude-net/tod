"""RouterOS-only operations refuse other kinds of device before anything reaches the device."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker
from unittest.mock import AsyncMock

from app.middleware.rate_limit import limiter
from app.routers import config_backups, config_editor, remote_access, winbox_remote

pytestmark = pytest.mark.integration

SHA = "a" * 40
ENTRY = {"path": "/ip/address", "properties": {"comment": "demo"}}
# method, path under the device, body, what the refusal names
ROUTES = [
    ("GET", "/config-editor/browse", None, "the configuration editor"),
    ("POST", "/config-editor/add", ENTRY, "the configuration editor"),
    ("POST", "/config-editor/set", ENTRY | {"entry_id": "*1"}, "the configuration editor"),
    (
        "POST",
        "/config-editor/remove",
        {"path": "/ip/address", "entry_id": "*1"},
        "the configuration editor",
    ),
    (
        "POST",
        "/config-editor/execute",
        {"command": "/ip/address/print"},
        "the configuration editor",
    ),
    ("POST", "/config/backups", None, "backup and restore"),
    ("POST", "/config/checkpoint", None, "backup and restore"),
    ("POST", "/config/preview-restore", {"commit_sha": SHA}, "backup and restore"),
    ("POST", "/config/restore-jobs", {"commit_sha": SHA}, "backup and restore"),
    ("POST", "/config/restore", {"commit_sha": SHA}, "backup and restore"),
    ("POST", "/config/emergency-rollback", None, "backup and restore"),
    ("POST", "/config-snapshot/trigger", None, "backup and restore"),
    ("POST", "/winbox-session", None, "a remote session"),
    ("POST", "/ssh-session", {}, "a remote session"),
    ("POST", "/winbox-remote-sessions", {}, "a remote session"),
]


class Reached(Exception):
    """The request got as far as the poller, the device or a session store."""


@pytest.fixture
async def world(test_app, service_engine, admin_session, auth_headers_factory, monkeypatch):
    """A router, an SNMP device and a Proxmox guest in one organization; a second organization."""
    monkeypatch.setattr(
        "app.database.AdminAsyncSessionLocal",
        async_sessionmaker(service_engine, expire_on_commit=False),
    )
    monkeypatch.setattr(limiter, "enabled", False)
    for router in (remote_access.router, winbox_remote.router):
        test_app.include_router(router, prefix="/api")
    beyond = []
    for owner, names in (
        (
            config_editor.routeros_proxy,
            ("browse_menu", "add_entry", "update_entry", "remove_entry", "execute_cli"),
        ),
        (config_backups.backup_service, ("run_backup", "capture_export", "read_backup_file")),
        (config_backups.restore_service, ("restore_config", "rollback_to_pre_push")),
        (config_backups, ("_get_nats", "get_redis")),
        (remote_access, ("_get_nats", "_get_redis")),
        (winbox_remote, ("_get_nats", "_get_redis")),
    ):
        for name in names:
            beyond.append(AsyncMock(side_effect=Reached(name)))
            monkeypatch.setattr(owner, name, beyond[-1])

    owner = await auth_headers_factory(admin_session, role="operator")
    other = await auth_headers_factory(admin_session, role="tenant_admin")
    devices = {}
    for kind in ("routeros", "snmp", "proxmox"):
        devices[kind] = uuid.uuid4()
        await admin_session.execute(
            text("""INSERT INTO devices
                (id,tenant_id,hostname,ip_address,device_type,status,api_port,api_ssl_port,
                 proxmox_id,proxmox_source_id)
                VALUES (:id,:tenant,:name,:address,:kind,'online',8728,8729,
                 CASE WHEN :kind='proxmox' THEN CAST(:id AS uuid) END,
                 CASE WHEN :kind='proxmox' THEN CAST(:id AS uuid) END)"""),
            {
                "id": devices[kind],
                "tenant": uuid.UUID(owner["tenant_id"]),
                "name": f"{kind}-{devices[kind].hex[:8]}",
                # A Proxmox resource has no address of its own.
                "address": "" if kind == "proxmox" else f"192.0.2.{30 + len(devices)}",
                "kind": kind,
            },
        )
    await admin_session.commit()
    return owner, other, devices, beyond


@pytest.mark.parametrize("method,path,body,what", ROUTES, ids=[r[1] for r in ROUTES])
async def test_route_refuses_other_kinds_first(method, path, body, what, world, client):
    owner, other, devices, beyond = world

    async def call(kind, who, tenant):
        """The response text, or None when the request went on towards the device."""
        url = f"/api/tenants/{tenant['tenant_id']}/devices/{devices[kind]}{path}"
        try:
            response = await client.request(method, url, json=body, headers=who["headers"])
        except Reached:
            return None, None
        return response.status_code, response.json()

    def reached():
        return sum(mock.await_count for mock in beyond)

    sentence = f"This device is not a RouterOS device, so {what} is not available."
    for kind in ("snmp", "proxmox"):
        assert await call(kind, owner, owner) == (409, {"detail": sentence}), kind
        assert reached() == 0, kind
        # Another organization learns nothing about the device, on either path.
        status, answer = await call(kind, other, owner)
        assert status == 403 and "RouterOS" not in str(answer)
        assert reached() == 0
    status, answer = await call("snmp", other, other)
    assert "RouterOS" not in str(answer)
    before = reached()

    status, answer = await call("routeros", owner, owner)
    assert "not a RouterOS device" not in str(answer)
    if path == "/winbox-session":
        # The retired workstation route checks scope and kind, then stops.
        assert (status, answer) == (410, {"detail": "Use WinBox in the browser"})
        assert await call("routeros", other, other) == (404, {"detail": "Device not found"})
        assert not any(mock.called for mock in beyond)
    elif path == "/config/emergency-rollback":
        # Nothing to roll back to on a new device; the route says so after the kind check.
        assert (status, answer) == (404, {"detail": "No pre-push backup found for rollback"})
    else:
        assert reached() > before, (status, answer)
        if path == "/winbox-remote-sessions":
            winbox_remote._get_redis.assert_awaited_once()
    before = reached()
    status, answer = await call("routeros", other, owner)
    assert status == 403
    assert reached() == before


async def test_a_device_stored_without_a_kind_is_a_router(world, client, admin_session):
    """The column cannot be empty and defaults to RouterOS, so such a row is served as a router."""
    owner, other, devices, beyond = world
    made = uuid.uuid4()
    row = {"id": made, "tenant": uuid.UUID(owner["tenant_id"])}
    await admin_session.execute(
        text("""INSERT INTO devices (id,tenant_id,hostname,ip_address,status,api_port,api_ssl_port)
                VALUES (:id,:tenant,'no-kind-demo','192.0.2.39','online',8728,8729)"""),
        row,
    )
    await admin_session.commit()
    stored = await admin_session.scalar(text("SELECT device_type FROM devices WHERE id=:id"), row)
    assert stored == "routeros"
    with pytest.raises(Reached):
        await client.get(
            f"/api/tenants/{owner['tenant_id']}/devices/{made}/config-editor/browse",
            headers=owner["headers"],
        )
    answer = await client.get(
        f"/api/tenants/{owner['tenant_id']}/devices/{made}/capabilities", headers=owner["headers"]
    )
    assert answer.json()["provider"] == "routeros"
    with pytest.raises(IntegrityError):
        await admin_session.execute(
            text("UPDATE devices SET device_type = NULL WHERE id = :id"), {"id": made}
        )
    await admin_session.rollback()
