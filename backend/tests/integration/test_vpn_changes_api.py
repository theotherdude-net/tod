"""VPN changes are recorded, and the server address is only ever an address."""

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def vpn_database(service_engine, monkeypatch):
    monkeypatch.setattr(
        "app.database.AdminAsyncSessionLocal",
        async_sessionmaker(service_engine, expire_on_commit=False),
    )
    with patch("app.services.vpn_service.sync_wireguard_config", new_callable=AsyncMock):
        yield


async def test_vpn_changes_are_audited(
    client, auth_headers_factory, admin_session, create_test_device
):
    auth = await auth_headers_factory(admin_session, role="tenant_admin")
    device = await create_test_device(admin_session, auth["tenant_id"])
    await admin_session.commit()
    base, headers = f"/api/tenants/{auth['tenant_id']}/vpn", auth["headers"]
    made = await client.post(base, headers=headers, json={"endpoint": "vpn.example.net"})
    assert made.status_code == 201, made.text
    assert made.json()["endpoint"] == "vpn.example.net:51820"
    peer = await client.post(f"{base}/peers", headers=headers, json={"device_id": str(device.id)})
    assert peer.status_code == 201, peer.text
    changed = await client.patch(base, headers=headers, json={"endpoint": "192.0.2.9:51821"})
    assert changed.json()["endpoint"] == "192.0.2.9:51821"
    assert (await client.patch(base, headers=headers, json={"is_enabled": False})).is_success
    gone = await client.delete(f"{base}/peers/{peer.json()['id']}", headers=headers)
    assert gone.status_code == 204
    assert (await client.delete(base, headers=headers)).status_code == 204
    actions = await admin_session.scalars(
        text(
            "SELECT action FROM audit_logs WHERE tenant_id=:t AND user_id=:u "
            "AND action LIKE 'vpn%' ORDER BY created_at"
        ),
        {"t": auth["tenant_id"], "u": auth["user_id"]},
    )
    assert list(actions) == [
        "vpn_setup",
        "vpn_peer_added",
        "vpn_updated",
        "vpn_updated",
        "vpn_peer_removed",
        "vpn_deleted",
    ]


@pytest.mark.parametrize(
    "endpoint",
    [
        "vpn.example.net; /user add name=x group=full password=x",
        "vpn.example.net\n/system reset-configuration",
        "vpn.example.net:0",
        "vpn.example.net:70000",
        "https://vpn.example.net",
        "vpn.example.net:443:51820",
        "$(x)",
        "",
    ],
)
async def test_server_address_is_only_an_address(
    client, auth_headers_factory, admin_session, endpoint
):
    """It is written into commands an administrator runs on a router."""
    auth = await auth_headers_factory(admin_session, role="operator")
    base, headers = f"/api/tenants/{auth['tenant_id']}/vpn", auth["headers"]
    assert (await client.post(base, headers=headers, json={})).status_code == 201
    refused = await client.patch(base, headers=headers, json={"endpoint": endpoint})
    assert refused.status_code == 422, refused.text


async def test_default_server_address_leaves_out_the_web_port(
    client, auth_headers_factory, admin_session, monkeypatch
):
    monkeypatch.setattr(settings, "CORS_ORIGINS", "https://tod.example.net:8443")
    auth = await auth_headers_factory(admin_session, role="operator")
    made = await client.post(
        f"/api/tenants/{auth['tenant_id']}/vpn", headers=auth["headers"], json={}
    )
    assert made.json()["endpoint"] == "tod.example.net:51820"
