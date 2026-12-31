"""Each capability the answer lists, held against the route it stands for, per kind of device."""

import uuid

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from unittest.mock import AsyncMock

from app.config import settings
from app.routers import config_editor, remote_access
from app.services import device as device_service
from app.services import firmware_service

pytestmark = pytest.mark.integration

# kind the answer names, stored device type, linked to a UniFi site
KINDS = [
    ("routeros", "routeros", False),
    ("snmp", "snmp", False),
    ("unifi", "snmp", True),
    ("proxmox", "proxmox", False),
    ("unknown", "unknown", False),
]
ROUTEROS = {"configuration", "backups", "terminal", "firmware"}


@pytest.fixture
async def world(
    client,
    test_app,
    service_engine,
    admin_session,
    auth_headers_factory,
    create_test_user,
    monkeypatch,
):
    """Two organizations; the first has a viewer and an operator."""
    as_service = async_sessionmaker(service_engine, expire_on_commit=False)
    monkeypatch.setattr("app.database.AdminAsyncSessionLocal", as_service)
    monkeypatch.setattr(firmware_service, "AdminAsyncSessionLocal", as_service)
    test_app.include_router(remote_access.router, prefix="/api")
    operator = await auth_headers_factory(admin_session, role="operator")
    viewer = await auth_headers_factory(
        admin_session, role="viewer", existing_tenant_id=uuid.UUID(operator["tenant_id"])
    )
    other = await auth_headers_factory(admin_session, role="tenant_admin")
    async with Redis.from_url(settings.REDIS_URL, decode_responses=True) as redis:
        monkeypatch.setattr(remote_access, "_redis", redis)
        yield operator, viewer, other


@pytest.mark.parametrize("kind,device_type,linked", KINDS, ids=[k[0] for k in KINDS])
async def test_each_listed_capability_against_its_route(
    kind, device_type, linked, world, client, admin_session, create_test_device, monkeypatch
):
    operator, viewer, other = world
    tenant = uuid.UUID(operator["tenant_id"])
    device = await create_test_device(admin_session, tenant_id=tenant, ip_address="192.0.2.22")
    await admin_session.execute(
        # A Proxmox resource has no address of its own and names its cluster and source.
        text("""UPDATE devices SET device_type=:kind,
                ip_address=CASE WHEN :kind='proxmox' THEN '' ELSE ip_address END,
                proxmox_id=CASE WHEN :kind='proxmox' THEN CAST(:link AS uuid) END,
                proxmox_source_id=CASE WHEN :kind='proxmox' THEN CAST(:link AS uuid) END
                WHERE id=:device"""),
        {"kind": device_type, "link": str(uuid.uuid4()), "device": device.id},
    )
    await admin_session.execute(
        text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,message)
                VALUES (:device,:tenant,'firing','critical','demo_metric','demo alert')"""),
        {"device": device.id, "tenant": tenant},
    )
    await admin_session.commit()
    monkeypatch.setattr(
        device_service, "_unifi_targets", AsyncMock(return_value={device.id} if linked else set())
    )
    browse = AsyncMock(return_value={"success": True, "data": [{"name": "demo"}]})
    monkeypatch.setattr(config_editor.routeros_proxy, "browse_menu", browse)

    mine = f"/api/tenants/{tenant}/devices/{device.id}"
    theirs = f"/api/tenants/{other['tenant_id']}/devices/{device.id}"

    async def answer(headers, path=mine):
        response = await client.get(path + "/capabilities", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["provider"] == kind
        assert "192.0.2.22" not in response.text and device.hostname not in response.text
        return {item["id"]: item["state"] for item in response.json()["capabilities"]}

    got = await answer(operator["headers"])
    assert set(got) == {"inventory", "alerts"} | ROUTEROS
    missing = "unknown" if kind == "unknown" else "unsupported"
    for name in ROUTEROS:
        assert got[name] == ("supported" if kind == "routeros" else missing), name
    seen = await answer(viewer["headers"])
    assert seen == got | {"terminal": "denied"}

    # inventory: the device is read, by its own organization only.
    assert got["inventory"] == "supported"
    assert (await client.get(mine, headers=viewer["headers"])).status_code == 200
    # alerts: kept and read for every kind of device.
    assert got["alerts"] == "supported"
    alerts = await client.get(mine + "/alerts", headers=viewer["headers"])
    assert alerts.status_code == 200, alerts.text
    assert [item["metric"] for item in alerts.json()["items"]] == ["demo_metric"]
    # firmware: the overview lists RouterOS devices and no other kind.
    overview = await client.get(
        f"/api/tenants/{tenant}/firmware/overview", headers=viewer["headers"]
    )
    assert overview.status_code == 200, overview.text
    assert (str(device.id) in overview.text) == (got["firmware"] == "supported")

    if kind == "routeros":
        # configuration, backups and terminal: the routes serve a router.
        menu = await client.get(mine + "/config-editor/browse", headers=viewer["headers"])
        assert menu.status_code == 200 and menu.json()["entries"] == [{"name": "demo"}]
        backups = await client.get(mine + "/config/backups", headers=viewer["headers"])
        assert backups.status_code == 200 and backups.json() == []
        session = await client.post(mine + "/ssh-session", json={}, headers=operator["headers"])
        assert session.status_code == 200, session.text
        redis = await remote_access._get_redis()
        key = "ssh:token:" + session.json()["token"]
        try:
            assert 0 < await redis.ttl(key) <= 120
        finally:
            await redis.delete(key)
        refused = await client.post(mine + "/ssh-session", json={}, headers=viewer["headers"])
        assert refused.status_code == 403  # as the viewer's answer says

    # Another organization: every route refuses, as reading the device does.
    for base, expected in ((mine, 403), (theirs, 404)):
        read = await client.get(base, headers=other["headers"])
        asked = await client.get(base + "/capabilities", headers=other["headers"])
        assert read.status_code == expected
        assert (asked.status_code, asked.json()) == (read.status_code, read.json())
    assert (await client.get(mine + "/alerts", headers=other["headers"])).status_code == 403
    empty = await client.get(theirs + "/alerts", headers=other["headers"])
    assert empty.status_code == 200 and empty.json()["items"] == []
    overview = await client.get(
        f"/api/tenants/{other['tenant_id']}/firmware/overview", headers=other["headers"]
    )
    assert overview.status_code == 200 and str(device.id) not in overview.text
    for path in ("/config-editor/browse", "/config/backups"):
        assert (await client.get(mine + path, headers=other["headers"])).status_code == 403
    assert (
        await client.post(mine + "/ssh-session", json={}, headers=other["headers"])
    ).status_code == 403
    assert (
        await client.post(theirs + "/ssh-session", json={}, headers=other["headers"])
    ).status_code == 404
    hidden = await client.get(theirs + "/config-editor/browse", headers=other["headers"])
    assert hidden.status_code == 404
    assert browse.await_count == (1 if kind == "routeros" else 0)


async def test_refusals_match_reading_the_device(client, admin_session, auth_headers_factory):
    owner = await auth_headers_factory(admin_session, role="viewer")
    for path, headers in (
        (f"/api/tenants/{owner['tenant_id']}/devices/{uuid.uuid4()}", owner["headers"]),
        (f"/api/tenants/{owner['tenant_id']}/devices/{uuid.uuid4()}", {}),
    ):
        read = await client.get(path, headers=headers)
        asked = await client.get(path + "/capabilities", headers=headers)
        assert read.status_code in (401, 404)
        assert (asked.status_code, asked.json()) == (read.status_code, read.json())


async def test_offline_router(client, admin_session, auth_headers_factory, create_test_device):
    owner = await auth_headers_factory(admin_session, role="operator")
    device = await create_test_device(
        admin_session,
        tenant_id=uuid.UUID(owner["tenant_id"]),
        ip_address="192.0.2.23",
        status="offline",
    )
    await admin_session.commit()
    base = f"/api/tenants/{owner['tenant_id']}/devices/{device.id}"
    response = await client.get(base + "/capabilities", headers=owner["headers"])
    got = {item["id"]: item["state"] for item in response.json()["capabilities"]}
    assert got["configuration"] == "unavailable" and got["backups"] == "supported"
    # The editor refuses the same device for the same reason.
    menu = await client.get(base + "/config-editor/browse", headers=owner["headers"])
    assert menu.status_code == 409
