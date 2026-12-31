"""Maintenance windows: a change that silences alerts is recorded, and times stay in order."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration

START, END = "2030-01-01T10:00:00Z", "2030-01-01T11:00:00Z"


async def test_every_change_is_audited_and_times_stay_in_order(
    client, auth_headers_factory, admin_session, service_engine, monkeypatch
):
    monkeypatch.setattr("app.database.AdminAsyncSessionLocal", async_sessionmaker(service_engine))
    auth = await auth_headers_factory(admin_session, role="operator")
    tenant, headers = auth["tenant_id"], auth["headers"]
    base = f"/api/tenants/{tenant}/maintenance-windows"
    made = await client.post(
        base, headers=headers, json={"name": "Night", "start_at": START, "end_at": END}
    )
    assert made.status_code == 201, made.text
    one = f"{base}/{made.json()['id']}"

    for wrong in ({"end_at": START}, {"start_at": "2030-01-02T00:00:00Z"}):
        refused = await client.put(one, headers=headers, json=wrong)
        assert refused.status_code == 422, refused.text
    kept = (await client.get(base, headers=headers)).json()[0]
    assert kept["start_at"].startswith("2030-01-01T10") and kept["end_at"].startswith(
        "2030-01-01T11"
    )

    changed = await client.put(one, headers=headers, json={"notes": "", "suppress_alerts": False})
    assert changed.status_code == 200 and changed.json()["notes"] == ""
    assert (await client.delete(one, headers=headers)).status_code == 204
    actions = await admin_session.scalars(
        text(
            "SELECT action FROM audit_logs WHERE tenant_id=:t AND user_id=:u "
            "AND resource_type='maintenance_window' ORDER BY created_at"
        ),
        {"t": tenant, "u": auth["user_id"]},
    )
    # Refused edits change nothing, so they are not listed.
    assert list(actions) == ["maintenance_create", "maintenance_update", "maintenance_delete"]
