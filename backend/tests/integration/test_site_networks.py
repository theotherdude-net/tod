"""An address inside a site network allotted to another organization is refused when saved.

A device recorded there before the network was allotted is kept and counted for the operator.
"""

import json
import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.routers import checks as check_routes
from app.services import system_checks

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
SETTING = "TOD_VPN_SITE_ROUTES"
ALLOTTED = "198.51.100.0/24"
RESERVED = "Address is reserved by the TOD operator"


@pytest_asyncio.fixture
async def two(
    test_app, client, admin_session, service_engine, auth_headers_factory, create_test_device,
    monkeypatch,
):  # fmt: skip
    test_app.include_router(check_routes.router, prefix="/api")
    db = admin_session
    monkeypatch.delenv(SETTING, raising=False)
    monkeypatch.delenv("TOD_DEVICE_DENY_CIDRS", raising=False)
    owner = await auth_headers_factory(db, role="tenant_admin")
    other = await auth_headers_factory(db, role="tenant_admin")
    # Recorded by the other organization before the network was allotted to the owner.
    inside = (await create_test_device(db, other["tenant_id"], ip_address="198.51.100.9")).id
    outside = (await create_test_device(db, other["tenant_id"], ip_address="203.0.113.9")).id
    mine = (await create_test_device(db, owner["tenant_id"], ip_address="203.0.113.20")).id
    await db.commit()
    # The system check reads as the service role, as in an installation.
    monkeypatch.setattr(system_checks, "AdminAsyncSessionLocal", async_sessionmaker(service_engine))

    async def call(who, method, path, **kw):
        url = f"/api/tenants/{who['tenant_id']}/{path}"
        return await client.request(method, url, headers=who["headers"], **kw)

    async def counted():
        line = await system_checks.site_networks_line()
        if line is None:
            return None
        # With none inside the line passes and gives no number.
        return 0 if line["ok"] else int(line["detail"].split()[0])

    return dict(
        owner=owner,
        other=other,
        inside=inside,
        outside=outside,
        mine=mine,
        call=call,
        counted=counted,
    )


def allot(monkeypatch, who, networks=(ALLOTTED,)):
    monkeypatch.setenv(SETTING, json.dumps({str(who["tenant_id"]): list(networks)}))


def new_device(address):
    return dict(
        hostname=f"new-{uuid.uuid4().hex[:8]}",
        ip_address=address,
        device_type="snmp",
        community="fixture",
    )


def ping(address):
    return dict(name=f"ping-{uuid.uuid4().hex[:8]}", kind="ping", target=address)


async def test_another_organizations_site_network_is_refused_at_save(two, monkeypatch):
    s, call = two, two["call"]
    owner, other = s["owner"], s["other"]
    assert await s["counted"]() is None

    allot(monkeypatch, owner)
    before = await s["counted"]()
    assert before >= 1

    # The device recorded earlier is kept and can still be edited, with or without its address.
    for body in (dict(hostname="kept"), dict(hostname="kept", ip_address="198.51.100.9")):
        r = await call(other, "PUT", f"devices/{s['inside']}", json=body)
        assert r.status_code == 200, r.text

    # A changed address, a new device and a check target inside it are refused, in the words
    # used for the operator's own reserved networks.
    for r in (
        await call(other, "PUT", f"devices/{s['outside']}", json=dict(ip_address="198.51.100.10")),
        await call(other, "POST", "devices", json=new_device("198.51.100.11")),
        await call(other, "POST", "checks", json=ping("198.51.100.12")),
    ):
        assert (r.status_code, r.json()["detail"]) == (403, RESERVED), r.text
    assert str(owner["tenant_id"]) not in r.text
    assert await s["counted"]() == before

    # The organization it is allotted to may use it.
    r = await call(owner, "POST", "checks", json=ping("198.51.100.12"))
    assert r.status_code == 201, r.text
    r = await call(owner, "PUT", f"devices/{s['mine']}", json=dict(ip_address="198.51.100.13"))
    assert r.status_code == 200, r.text
    # Outside every allotment nothing changes for anybody.
    r = await call(other, "POST", "checks", json=ping("203.0.113.12"))
    assert r.status_code == 201, r.text

    # Moving the kept device out lowers the count by one.
    r = await call(other, "PUT", f"devices/{s['inside']}", json=dict(ip_address="203.0.113.10"))
    assert r.status_code == 200, r.text
    assert await s["counted"]() == before - 1


async def test_unreadable_table_closes_private_addresses_for_everyone(two, monkeypatch):
    s, call = two, two["call"]
    # Not JSON, and an organization listed twice, are both a table that cannot be read.
    twice = '{"%s": ["198.51.100.0/24"], "%s": ["203.0.113.0/24"]}' % (
        (s["owner"]["tenant_id"],) * 2
    )
    for value in ("{", twice):
        await unreadable(s, call, monkeypatch, value)


async def unreadable(s, call, monkeypatch, value):
    monkeypatch.setenv(SETTING, value)
    said = "Addresses cannot be checked: the operator's table of site networks is not valid."
    # Private addresses on purpose: they are the class an unreadable table closes.
    for who in (s["owner"], s["other"]):
        r = await call(who, "POST", "checks", json=ping("192.168.50.5"))
        assert (r.status_code, r.json()["detail"]) == (503, said), r.text
        r = await call(who, "POST", "devices", json=new_device("192.168.50.6"))
        assert (r.status_code, r.json()["detail"]) == (503, said), r.text
        r = await call(who, "POST", "checks", json=ping("203.0.113.13"))
        assert r.status_code == 201, r.text
    line = await system_checks.site_networks_line()
    assert line["ok"] is False and line["detail"].startswith("TOD_VPN_SITE_ROUTES cannot be read.")
