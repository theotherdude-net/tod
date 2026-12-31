"""Access that is taken away stops on the next request to every telemetry read.

Requests run under the application login with row-level security. Keys are checked and
people are changed under the service login, as in an installation.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.routers import checks as check_routes
from app.routers import flows as flow_routes
from app.routers import telemetry
from app.services import api_key_service

from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
# The read, the key scopes it asks for, and how many rows the fixture gives it.
READS = {
    "events": ("/telemetry/events", ("logs:read",)),
    "flows": ("/flows/top?device_id={device}", ("flows:read",)),
    "checks": ("/checks", ("alerts:read", "devices:read")),
    "check_places": ("/checks/places", ("alerts:read", "devices:read")),
    "check_results": ("/checks/{check}/results", ("alerts:read", "devices:read")),
}


@pytest_asyncio.fixture
async def reads(
    test_app, client, admin_session, service_engine, auth_headers_factory, create_test_device,
    monkeypatch,
):  # fmt: skip
    for router in (telemetry.logs, flow_routes.router, check_routes.router):
        test_app.include_router(router, prefix="/api")
    # A superuser here would pass every grant and policy.
    _bind_session_factory(monkeypatch, api_key_service, service_engine)
    db = admin_session
    owner = await auth_headers_factory(db, role="tenant_admin")
    tenant = owner["tenant_id"]
    people = {
        name: await auth_headers_factory(db, role="viewer", existing_tenant_id=tenant)
        for name in ("removed", "changed", "staying")
    }
    device = await create_test_device(db, tenant, ip_address="192.0.2.21")
    at = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=5)
    p = dict(t=tenant, d=device.id, at=at)
    await db.execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,
                binding_id,binding_revision,message,source_address,collector)
            VALUES(:at,gen_random_uuid(),:t,:d,'syslog','bound',gen_random_uuid(),1,
                'fixture line','192.0.2.21','main')"""),
        p,
    )
    await db.execute(
        text("""INSERT INTO flow_minutes(minute,batch_id,seq,tenant_id,device_id,binding_id,
                binding_revision,in_if,out_if,src,dst,proto,service_port,bytes,packets)
            VALUES(:at,gen_random_uuid(),0,:t,:d,gen_random_uuid(),1,1,2,'198.51.100.7',
                '203.0.113.1',6,443,1000,10)"""),
        p,
    )
    check = await db.scalar(
        text("""INSERT INTO checks(tenant_id,name,kind,target,device_id)
            VALUES(:t,'gateway','ping','192.0.2.1',:d) RETURNING id"""),
        p,
    )
    await db.execute(
        text("""INSERT INTO check_results(at,tenant_id,check_id,state)
            VALUES(:at,:t,:c,'ok')"""),
        dict(p, c=check),
    )
    await db.commit()

    async def get(name, who):
        path = READS[name][0].format(device=device.id, check=check)
        return await client.get(f"/api/tenants/{tenant}{path}", headers=who["headers"])

    async def key(name):
        made = await api_key_service.create_api_key(
            db, uuid.UUID(tenant), uuid.UUID(owner["user_id"]), "fixture", list(READS[name][1])
        )
        return dict(headers={"Authorization": "Bearer " + made["key"]}, id=made["id"])

    async def member(method, who, **kw):
        """An admin changes a member through the route the Users screen calls."""
        return await client.request(
            method,
            f"/api/tenants/{tenant}/users/{who['user_id']}",
            headers=owner["headers"],
            **kw,
        )

    yield dict(db=db, owner=owner, tenant=tenant, get=get, key=key, member=member, **people)
    await db.rollback()
    for table in ("telemetry_events", "flow_minutes", "check_results", "checks", "audit_logs"):
        await db.execute(text(f"DELETE FROM {table} WHERE tenant_id=:t"), dict(t=tenant))
    await db.commit()


@pytest.mark.parametrize("name", READS)
async def test_revoked_access_isolation(reads, name):
    s = reads
    reader = await s["key"](name)
    everyone = (s["owner"], s["removed"], s["changed"], s["staying"], reader)
    for who in everyone:
        reply = await s["get"](name, who)
        assert reply.status_code == 200, reply.text
        assert len(reply.json()["items"]) >= 1

    # A member who is deactivated, and one whose role is changed, hold sessions issued before.
    assert (await s["member"]("DELETE", s["removed"])).status_code == 204
    changed = await s["member"]("PUT", s["changed"], json=dict(role="operator"))
    assert changed.status_code == 200, changed.text
    assert await api_key_service.revoke_api_key(s["db"], uuid.UUID(s["tenant"]), reader["id"])

    for who in (s["removed"], s["changed"], reader):
        reply = await s["get"](name, who)
        assert reply.status_code == 401, reply.text
        assert "items" not in reply.json()
    # Nobody else lost anything.
    for who in (s["owner"], s["staying"]):
        assert (await s["get"](name, who)).status_code == 200
