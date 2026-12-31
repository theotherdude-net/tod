"""The audit and credential records can be searched by what they really hold."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.routers import audit_logs, transparency

pytestmark = pytest.mark.integration


async def _audit(session, tenant, action, user=None, at=datetime(2026, 1, 1, tzinfo=UTC)):
    await session.execute(
        text("INSERT INTO audit_logs(tenant_id,user_id,action,created_at) VALUES(:t,:u,:a,:at)"),
        {"t": tenant, "u": user, "a": action, "at": at},
    )


async def test_audit_is_searched_by_person_across_every_page(
    client, auth_headers_factory, admin_session
):
    auth = await auth_headers_factory(admin_session)
    other = await auth_headers_factory(admin_session)
    tenant, headers = auth["tenant_id"], auth["headers"]
    email = await admin_session.scalar(
        text("SELECT email FROM users WHERE id=:u"), {"u": auth["user_id"]}
    )
    for _ in range(3):
        await _audit(admin_session, tenant, "config_set")
    # Older than the rest, so it is on a later page.
    await _audit(
        admin_session, tenant, "site.created", auth["user_id"], datetime(2025, 1, 1, tzinfo=UTC)
    )
    await _audit(admin_session, other["tenant_id"], "secret_action", other["user_id"])
    await admin_session.commit()
    base = f"/api/tenants/{tenant}/audit-logs"

    found = (
        await client.get(base, headers=headers, params={"user": email[:12].upper(), "per_page": 2})
    ).json()
    assert found["total"] == 1 and found["items"][0]["action"] == "site.created"
    # Typed text is text. It is not a pattern.
    assert (await client.get(base, headers=headers, params={"user": "%"})).json()["total"] == 0
    exported = await client.get(base, headers=headers, params={"user": email, "format": "csv"})
    assert "site.created" in exported.text and "config_set" not in exported.text

    dates = {"date_from": "2024-12-31T06:00:00Z", "date_to": "2025-01-02T05:59:59Z"}
    for extra in ({}, {"format": "csv"}):
        dated = await client.get(base, headers=headers, params=dates | extra)
        assert dated.status_code == 200, dated.text
        assert "site.created" in dated.text and "config_set" not in dated.text

    actions = await client.get(f"{base}/actions", headers=headers)
    assert actions.json() == ["config_set", "site.created"]
    refused = await client.get(f"{base}/actions", headers=other["headers"])
    assert refused.status_code == 403


async def test_pages_of_entries_from_one_instant_do_not_overlap(
    client, auth_headers_factory, admin_session
):
    auth = await auth_headers_factory(admin_session)
    for _ in range(9):
        await _audit(admin_session, auth["tenant_id"], "config_set")
    await admin_session.commit()
    seen = []
    for page in (1, 2, 3):
        reply = await client.get(
            f"/api/tenants/{auth['tenant_id']}/audit-logs",
            headers=auth["headers"],
            params={"page": page, "per_page": 3},
        )
        seen += [item["id"] for item in reply.json()["items"]]
    assert len(set(seen)) == 9


async def test_credential_use_counts_and_exports_are_bounded(
    client, auth_headers_factory, admin_session, create_test_device, monkeypatch
):
    auth = await auth_headers_factory(admin_session)
    tenant, headers = auth["tenant_id"], auth["headers"]
    device = await create_test_device(admin_session, tenant)
    rows = [("decrypt_credentials", "poller_poll", device.id, "now()")] * 3
    rows += [("create_key_set", None, None, "now()-interval '3 days'")]
    for action, reason, device_id, at in rows:
        await admin_session.execute(
            text(
                "INSERT INTO key_access_log(tenant_id,device_id,action,justification,created_at) "
                f"VALUES(:t,:d,:a,:j,{at})"
            ),
            {"t": tenant, "d": device_id, "a": action, "j": reason},
        )
    await admin_session.commit()
    base = f"/api/tenants/{tenant}/transparency-logs"
    stats = (await client.get(f"{base}/stats", headers=headers)).json()
    assert stats == {
        "total_events": 4,
        "earlier_events": 0,
        "events_last_24h": 3,
        "unique_devices": 1,
        "justification_breakdown": {"poller_poll": 3, "system": 1},
        "action_breakdown": {"decrypt_credentials": 3, "create_key_set": 1},
    }
    # An entry without a reason counts as the system's, and can be asked for by that name.
    system = await client.get(base, headers=headers, params={"justification": "system"})
    assert [i["action"] for i in system.json()["items"]] == ["create_key_set"]

    dates = {"date_from": "2020-01-01T00:00:00Z", "date_to": "2020-01-02T00:00:00Z"}
    for path in (base, f"{base}/export"):
        dated = await client.get(path, headers=headers, params=dates)
        assert dated.status_code == 200 and "decrypt" not in dated.text

    monkeypatch.setattr(transparency, "EXPORT_ROWS", 2)
    monkeypatch.setattr(audit_logs, "EXPORT_ROWS", 2)
    lines = (await client.get(f"{base}/export", headers=headers)).text.strip().splitlines()
    assert len(lines) == 3 and all("decrypt_credentials" in line for line in lines[1:])
    for _ in range(4):
        await _audit(admin_session, tenant, "x" + uuid4().hex)
    await admin_session.commit()
    csv = await client.get(
        f"/api/tenants/{tenant}/audit-logs", headers=headers, params={"format": "csv"}
    )
    assert len(csv.text.strip().splitlines()) == 3
