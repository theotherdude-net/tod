"""Link health on the device page: access that is taken away, and the most one read takes."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.services import api_key_service, link_health

from .test_link_health import ether, link, page  # noqa: F401
from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_link_health_revoked_access_isolation(
    page,  # noqa: F811
    client,
    service_engine,
    auth_headers_factory,
    monkeypatch,
):
    s = page
    db, tenant = s["db"], str(s["owner"].id)
    # A superuser here would pass every grant and policy.
    _bind_session_factory(monkeypatch, api_key_service, service_engine)
    admin = await auth_headers_factory(db, role="tenant_admin", existing_tenant_id=tenant)
    keeper = await auth_headers_factory(db, role="operator", existing_tenant_id=tenant)
    people = {
        name: await auth_headers_factory(db, role="viewer", existing_tenant_id=tenant)
        for name in ("removed", "changed", "staying")
    }
    made = await api_key_service.create_api_key(
        db, uuid.UUID(tenant), uuid.UUID(keeper["user_id"]), "fixture", ["devices:read"]
    )
    reader = {"Authorization": "Bearer " + made["key"]}
    for i in range(2):
        await s["polled"](2 - i, [ether(link_downs=i)])

    async def read(headers):
        return await s["get"](headers=headers)

    everyone = [admin["headers"], reader] + [p["headers"] for p in people.values()]
    for headers in everyone:
        reply = await read(headers)
        assert reply.status_code == 200, reply.text
        assert [i["interface"] for i in reply.json()["items"]] == ["ether1"]

    # A member who is deactivated, and one whose role is changed, hold sessions issued before.
    users = f"/api/tenants/{tenant}/users/"
    gone = await client.delete(users + people["removed"]["user_id"], headers=admin["headers"])
    assert gone.status_code == 204, gone.text
    changed = await client.put(
        users + people["changed"]["user_id"], headers=admin["headers"], json=dict(role="operator")
    )
    assert changed.status_code == 200, changed.text
    assert await api_key_service.revoke_api_key(db, uuid.UUID(tenant), made["id"])

    for headers in (people["removed"]["headers"], people["changed"]["headers"], reader):
        reply = await read(headers)
        assert reply.status_code == 401, reply.text
        assert "items" not in reply.json()
    for headers in (admin["headers"], people["staying"]["headers"]):
        assert (await read(headers)).status_code == 200


async def test_link_health_bounds(page, app_session_factory):  # noqa: F811
    """One read takes at most 20,000 readings and 1,000 link-down events, the newest."""
    s = page
    db, now = s["db"], s["now"]
    p = dict(t=s["owner"].id, d=s["device"].id, now=now)
    assert (link_health.MAX_SAMPLES, link_health.MAX_EVENTS) == (20_000, 1_000)
    # One reading more than a read takes, all inside the 15-minute window.
    await db.execute(
        text("""INSERT INTO interface_health(time,tenant_id,device_id,interface,oper_up,link_downs)
            SELECT CAST(:now AS timestamptz) - n * interval '40 milliseconds',:t,:d,'ether1',true,0
            FROM generate_series(1,20001) n"""),
        p,
    )
    # One link-down line more than a read takes.
    await db.execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,
                binding_id,binding_revision,message,source_address,collector)
            SELECT CAST(:now AS timestamptz) - n * interval '500 milliseconds',gen_random_uuid(),
                :t,:d,'syslog','bound',gen_random_uuid(),1,'ether1 link down','192.0.2.21','main'
            FROM generate_series(1,1001) n"""),
        p,
    )
    await db.commit()
    stored = text("""SELECT (SELECT count(*) FROM interface_health WHERE device_id=:d),
        (SELECT count(*) FROM telemetry_events WHERE device_id=:d)""")
    assert tuple((await db.execute(stored, p)).one()) == (20_001, 1_001)
    await db.commit()

    async with app_session_factory(str(p["t"])) as scoped:
        samples, events, _ = await link_health.load(scoped, p["t"], p["d"], now)
    # The oldest of each is the one left out.
    assert len(samples) == 20_000
    assert min(r["time"] for r in samples) == now - 20_000 * timedelta(milliseconds=40)
    assert len(events) == 1_000
    assert min(e["at"] for e in events) == now - 1_000 * timedelta(milliseconds=500)
    # The page still answers, for one interface.
    reply = await s["get"]()
    assert reply.status_code == 200, reply.text
    assert [i["interface"] for i in reply.json()["items"]] == ["ether1"]
