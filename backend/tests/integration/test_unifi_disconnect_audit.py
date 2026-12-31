"""Disconnecting a UniFi site leaves a trace, as connecting one does."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration


async def test_disconnect_is_audited(
    auth_headers_factory, admin_session, admin_engine, monkeypatch
):
    from app.middleware.tenant_context import CurrentUser
    from app.routers import integrations

    monkeypatch.setattr(integrations, "AdminAsyncSessionLocal", async_sessionmaker(admin_engine))
    auth = await auth_headers_factory(admin_session, role="tenant_admin")
    tenant = uuid.UUID(str(auth["tenant_id"]))
    user = CurrentUser(user_id=uuid.UUID(str(auth["user_id"])), tenant_id=None, role="super_admin")
    site = await admin_session.scalar(
        text(
            "INSERT INTO unifi_sites(tenant_id,console_id,site_id,label,encrypted_key) "
            "VALUES(:t,'console-example',:s,'North tower','vault:v1:test') RETURNING id"
        ),
        {"t": tenant, "s": uuid.uuid4()},
    )
    await admin_session.commit()
    assert await integrations.disconnect(tenant, site, user) == {"removed": True}
    row = (
        await admin_session.execute(
            text(
                "SELECT user_id,resource_type,resource_id FROM audit_logs "
                "WHERE tenant_id=:t AND action='unifi_disconnected'"
            ),
            {"t": tenant},
        )
    ).one()
    assert row == (user.user_id, "unifi_site", str(site))
