"""Who gave whom access is on record, and an account's owner and rank are respected."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def quiet(service_engine, monkeypatch):
    monkeypatch.setattr("app.database.AdminAsyncSessionLocal", async_sessionmaker(service_engine))

    async def nothing(*_):
        return None

    monkeypatch.setattr("app.routers.users.get_redis", nothing)
    monkeypatch.setattr("app.routers.users.revoke_user_tokens", nothing)
    monkeypatch.setattr("app.routers.tenants._seed_starter_templates", nothing)


async def actions(session, tenant, kind):
    rows = await session.scalars(
        text(
            "SELECT action FROM audit_logs WHERE tenant_id=:t AND resource_type=:k "
            "ORDER BY created_at"
        ),
        {"t": tenant, "k": kind},
    )
    return list(rows)


async def test_account_changes_are_audited(client, auth_headers_factory, admin_session):
    auth = await auth_headers_factory(admin_session, role="tenant_admin")
    base, headers = f"/api/tenants/{auth['tenant_id']}/users", auth["headers"]
    body = {
        "name": "Pat",
        "email": "pat.audit@example.com",
        "password": "temporary-test-value",
        "role": "viewer",
    }
    made = await client.post(base, headers=headers, json=body)
    assert made.status_code == 201, made.text
    one = f"{base}/{made.json()['id']}"
    raised = await client.put(one, headers=headers, json={"role": "tenant_admin"})
    assert raised.status_code == 200, raised.text
    assert (await client.delete(one, headers=headers)).status_code == 204
    back = await client.put(one, headers=headers, json={"is_active": True})
    assert back.json()["is_active"] is True
    assert await actions(admin_session, auth["tenant_id"], "user") == [
        "user_created",
        "user_updated",
        "user_deactivated",
        "user_updated",
    ]
    blank = await client.put(one, headers=headers, json={"name": "  "})
    assert blank.status_code == 422


async def test_nobody_changes_their_own_access(client, auth_headers_factory, admin_session):
    auth = await auth_headers_factory(admin_session, role="tenant_admin")
    me = f"/api/tenants/{auth['tenant_id']}/users/{auth['user_id']}"
    for change in ({"role": "viewer"}, {"is_active": False}):
        refused = await client.put(me, headers=auth["headers"], json=change)
        assert refused.status_code == 400, refused.text
    renamed = await client.put(me, headers=auth["headers"], json={"name": "New name"})
    assert renamed.status_code == 200


async def test_an_organization_admin_cannot_touch_a_super_admin(
    client, auth_headers_factory, admin_session, create_test_user
):
    auth = await auth_headers_factory(admin_session, role="tenant_admin")
    root = await create_test_user(admin_session, auth["tenant_id"], role="super_admin")
    await admin_session.commit()
    one = f"/api/tenants/{auth['tenant_id']}/users/{root.id}"
    lowered = await client.put(one, headers=auth["headers"], json={"role": "viewer"})
    assert lowered.status_code == 403, lowered.text
    assert (await client.delete(one, headers=auth["headers"])).status_code == 403


async def test_organization_changes_are_audited(client, auth_headers_factory, admin_session):
    auth = await auth_headers_factory(admin_session, role="super_admin")
    # Migration 021 adds this one to every installation. The cleanup between tests removes it.
    await admin_session.execute(
        text(
            "INSERT INTO tenants(id,name) VALUES('00000000-0000-0000-0000-000000000000',"
            "'System (Internal)') ON CONFLICT DO NOTHING"
        )
    )
    await admin_session.commit()
    headers = auth["headers"]
    blank = await client.post("/api/tenants", headers=headers, json={"name": " "})
    assert blank.status_code == 422
    made = await client.post("/api/tenants", headers=headers, json={"name": "Audit Example"})
    assert made.status_code == 201, made.text
    org = made.json()["id"]
    again = await client.post("/api/tenants", headers=headers, json={"name": "Audit Example"})
    assert again.status_code == 409 and "organization" in again.json()["detail"].lower()
    renamed = await client.put(
        f"/api/tenants/{org}", headers=headers, json={"name": "Audit Example Two"}
    )
    assert renamed.status_code == 200
    assert await actions(admin_session, org, "organization") == [
        "organization_created",
        "organization_updated",
    ]
    assert (await client.delete(f"/api/tenants/{org}", headers=headers)).status_code == 204
    # The organization took its own log with it, so the deletion is kept with the installation.
    kept = await admin_session.scalar(
        text(
            "SELECT count(*) FROM audit_logs WHERE action='organization_deleted' "
            "AND resource_id=:o AND tenant_id='00000000-0000-0000-0000-000000000000'"
        ),
        {"o": org},
    )
    assert kept == 1
