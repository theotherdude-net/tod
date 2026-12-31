"""A device recorded before its network was reserved is kept. Only new and changed addresses are refused."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.services import alert_evaluator, event_publisher, system_checks

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
SETTING = "TOD_DEVICE_DENY_CIDRS"


@pytest.fixture
async def queue_clients(monkeypatch):
    """Close the clients opened by the health report on this test's event loop."""
    monkeypatch.setattr(event_publisher, "_nc", None)
    monkeypatch.setattr(alert_evaluator, "_redis_client", None)
    try:
        yield
    finally:
        try:
            if event_publisher._nc is not None:
                await event_publisher._nc.close()
        finally:
            if alert_evaluator._redis_client is not None:
                await alert_evaluator._redis_client.aclose()


async def test_device_recorded_before_the_list_is_kept_and_counted(
    client, auth_headers_factory, admin_session, service_engine, create_test_device,
    create_test_tenant, monkeypatch, queue_clients,
):  # fmt: skip
    db = admin_session
    tenant = await create_test_tenant(db)
    auth = await auth_headers_factory(db, existing_tenant_id=tenant.id, role="operator")
    base, headers = f"/api/tenants/{tenant.id}/devices", auth["headers"]
    # Recorded while nothing was reserved, as on an installation before the upgrade.
    monkeypatch.delenv(SETTING, raising=False)
    inside = await create_test_device(db, tenant.id, hostname="kept", ip_address="192.0.2.50")
    outside = await create_test_device(db, tenant.id, ip_address="198.51.100.50")
    inside, outside = inside.id, outside.id
    await db.commit()

    # The system check reads as the service role, as in an installation.
    monkeypatch.setattr(system_checks, "AdminAsyncSessionLocal", async_sessionmaker(service_engine))
    monkeypatch.setattr(system_checks, "dependencies", lambda: _none())

    async def warning():
        checks = (await system_checks.report())["checks"]
        return next((c for c in checks if c["name"] == "Reserved networks"), None)

    async def counted():
        found = await warning()
        # With none inside the line passes and gives no number.
        return 0 if found["ok"] else int(found["detail"].split()[0])

    assert await warning() is None

    # The upgrade: the network is now reserved.
    monkeypatch.setenv(SETTING, "192.0.2.0/24")
    before = await counted()
    assert before >= 1 and (await warning())["ok"] is False

    async def stored(device):
        await db.rollback()
        row = await db.execute(
            text("SELECT hostname,ip_address,status FROM devices WHERE id=:id"), dict(id=device)
        )
        return tuple(row.one())

    # Still listed, with what it had.
    listed = (await client.get(base, headers=headers)).json()["items"]
    assert {i["ip_address"] for i in listed} == {"192.0.2.50", "198.51.100.50"}
    assert await stored(inside) == ("kept", "192.0.2.50", "online")
    # Still editable, with or without its own address in the request.
    name = f"renamed-{uuid.uuid4().hex[:8]}"
    r = await client.put(f"{base}/{inside}", json=dict(hostname=name), headers=headers)
    assert r.status_code == 200, r.text
    r = await client.put(
        f"{base}/{inside}", json=dict(hostname=name, ip_address="192.0.2.50"), headers=headers
    )
    assert r.status_code == 200, r.text
    assert await stored(inside) == (name, "192.0.2.50", "online")

    # A changed address inside the network is refused, for this device and for another.
    for device in (inside, outside):
        r = await client.put(
            f"{base}/{device}", json=dict(ip_address="192.0.2.51"), headers=headers
        )
        assert (r.status_code, r.json()["detail"]) == (
            403,
            "Address is reserved by the TOD operator",
        )
    assert (await stored(inside))[1] == "192.0.2.50"
    assert (await stored(outside))[1] == "198.51.100.50"
    # So is a new device there.
    r = await client.post(
        base,
        json=dict(hostname="new", ip_address="192.0.2.52", device_type="snmp", community="fixture"),
        headers=headers,
    )
    assert r.status_code == 403, r.text
    assert await counted() == before

    # Moving the kept device out lowers the count by one.
    r = await client.put(f"{base}/{inside}", json=dict(ip_address="198.51.100.51"), headers=headers)
    assert r.status_code == 200, r.text
    assert await counted() == before - 1


async def _none():
    return []
