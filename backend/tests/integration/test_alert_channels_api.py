"""The offline rule can be sent to chosen channels, and channel changes are recorded."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration


async def test_offline_rule_takes_channels_and_nothing_else(
    client, auth_headers_factory, admin_session
):
    auth = await auth_headers_factory(admin_session, role="operator")
    tenant, headers = auth["tenant_id"], auth["headers"]
    rule = await admin_session.scalar(
        text(
            "INSERT INTO alert_rules(tenant_id,name,metric,operator,threshold,duration_polls,"
            "severity,is_default) "
            "VALUES(:t,'Device Offline','device_offline','eq',1,1,'critical',true) RETURNING id"
        ),
        {"t": tenant},
    )
    await admin_session.commit()
    base = f"/api/tenants/{tenant}"
    channel = await client.post(
        f"{base}/notification-channels",
        headers=headers,
        json={
            "name": "On call",
            "channel_type": "webhook",
            "webhook_url": "https://example.com/hook",
        },
    )
    assert channel.status_code == 201, channel.text
    kept = {
        "name": "Device Offline",
        "metric": "device_offline",
        "operator": "eq",
        "threshold": 1,
        "severity": "critical",
        "channel_ids": [channel.json()["id"]],
    }
    saved = await client.put(f"{base}/alert-rules/{rule}", headers=headers, json=kept)
    assert saved.status_code == 200, saved.text
    listed = (await client.get(f"{base}/alert-rules", headers=headers)).json()
    assert next(r for r in listed if r["id"] == str(rule))["channel_ids"] == kept["channel_ids"]

    for change in ({"metric": "cpu_load", "operator": "gt"}, {"threshold": 2}):
        refused = await client.put(
            f"{base}/alert-rules/{rule}", headers=headers, json=kept | change
        )
        assert refused.status_code == 422 and "offline" in refused.json()["detail"].lower()
    # The measure belongs to that one rule. No other can take it.
    made = await client.post(f"{base}/alert-rules", headers=headers, json=kept)
    assert made.status_code == 422


async def test_channel_changes_are_audited_without_their_secrets(
    client, auth_headers_factory, admin_session, service_engine, monkeypatch
):
    monkeypatch.setattr("app.database.AdminAsyncSessionLocal", async_sessionmaker(service_engine))
    seen = []
    from app.services import crypto

    async def keep(plaintext, _tenant):
        seen.append(plaintext)
        return "vault:test"

    monkeypatch.setattr(crypto, "encrypt_data_transit", keep)
    auth = await auth_headers_factory(admin_session, role="operator")
    base = f"/api/tenants/{auth['tenant_id']}/notification-channels"
    body = {
        "name": "Chat",
        "channel_type": "slack",
        "slack_webhook_url": "https://example.com/services/canary-secret",
    }
    made = await client.post(base, headers=auth["headers"], json=body)
    one = f"{base}/{made.json()['id']}"
    changed = await client.put(one, headers=auth["headers"], json=body | {"name": "Chat two"})
    assert changed.status_code == 200, changed.text
    mail = {"name": "Mail", "channel_type": "email", "smtp_host": "mail.example.com"}
    # An edit is held to the same fields as a new channel.
    assert (await client.put(one, headers=auth["headers"], json=mail)).status_code == 422
    assert (await client.delete(one, headers=auth["headers"])).status_code == 204
    actions = await admin_session.scalars(
        text(
            "SELECT action FROM audit_logs WHERE tenant_id=:t AND user_id=:u "
            "AND resource_type='notification_channel' ORDER BY created_at"
        ),
        {"t": auth["tenant_id"], "u": auth["user_id"]},
    )
    assert list(actions) == [
        "notification_channel_create",
        "notification_channel_update",
        "notification_channel_delete",
    ]
    assert seen and not any("canary-secret" in detail for detail in seen)
