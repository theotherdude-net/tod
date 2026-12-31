"""Uses of a credential become a daily total after 90 days, and none is lost or removed early."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services import retention_service

pytestmark = pytest.mark.integration


async def _use(session, tenant, device, days, user=None, reason="poller_poll"):
    await session.execute(
        text(
            "INSERT INTO key_access_log(tenant_id,device_id,user_id,action,justification,created_at)"
            " VALUES(:t,:d,:u,'decrypt_credentials',:r,:at)"
        ),
        dict(t=tenant, d=device, u=user, r=reason, at=datetime.now(UTC) - timedelta(days=days)),
    )


async def test_old_uses_become_daily_totals(
    client,
    auth_headers_factory,
    admin_session,
    create_test_device,
    service_engine,
    monkeypatch,
):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    monkeypatch.setattr(
        retention_service, "AdminAsyncSessionLocal", async_sessionmaker(service_engine)
    )
    monkeypatch.setattr(retention_service, "KEY_ACCESS_BATCH", 2)
    auth = await auth_headers_factory(admin_session)
    other = await auth_headers_factory(admin_session)
    tenant, headers = auth["tenant_id"], auth["headers"]
    device = (await create_test_device(admin_session, tenant, hostname="tower")).id
    for _ in range(5):
        await _use(admin_session, tenant, device, 100)
    await _use(admin_session, tenant, None, 100, reason=None)
    await _use(admin_session, tenant, None, 100, reason=None)
    await _use(admin_session, tenant, device, 100, user=auth["user_id"])
    await _use(admin_session, tenant, device, 89)
    await _use(admin_session, other["tenant_id"], None, 100)
    await admin_session.commit()

    assert await retention_service.fold_key_access() >= 8
    # Run again, and with a late arrival for a day that already has a total.
    await _use(admin_session, tenant, device, 100)
    await admin_session.commit()
    await retention_service.fold_key_access()

    left = await admin_session.execute(
        text("SELECT user_id IS NOT NULL AS person FROM key_access_log WHERE tenant_id=:t"),
        {"t": tenant},
    )
    # Only the recent one and the one that names a person keep their detail.
    assert sorted(left.scalars()) == [False, True]
    day = (datetime.now(UTC) - timedelta(days=100)).date().isoformat()
    base = f"/api/tenants/{tenant}/transparency-logs"
    totals = (await client.get(f"{base}/days", headers=headers)).json()
    assert totals["total"] == 2
    assert [
        (i["day"], i["device_name"], i["justification"], i["uses"]) for i in totals["items"]
    ] == [
        (day, "tower", "poller_poll", 6),
        (day, None, "system", 2),
    ]
    stats = (await client.get(f"{base}/stats", headers=headers)).json()
    assert stats["total_events"] == 10 and stats["earlier_events"] == 8
    assert stats["unique_devices"] == 1
    refused = await client.get(f"{base}/days", headers=other["headers"])
    assert refused.status_code == 403


async def test_no_role_can_remove_or_change_the_record(app_session, service_engine):
    for statement in (
        "DELETE FROM key_access_log",
        "DELETE FROM key_access_days",
        "UPDATE key_access_days SET uses=1",
        "INSERT INTO key_access_days SELECT * FROM key_access_days",
    ):
        async with service_engine.connect() as service:
            with pytest.raises(DBAPIError, match="permission denied"):
                await service.execute(text(statement))
    with pytest.raises(DBAPIError, match="permission denied"):
        await app_session.execute(text("SELECT fold_key_access(gen_random_uuid(), 1)"))
