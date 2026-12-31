"""Changing what is collected from a kind of device is on record, and its contents can be read back."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration


async def test_template_changes_are_audited_and_the_contents_come_back(
    client, auth_headers_factory, admin_session, service_engine, monkeypatch
):
    monkeypatch.setattr("app.database.AdminAsyncSessionLocal", async_sessionmaker(service_engine))
    auth = await auth_headers_factory(admin_session, role="tenant_admin")
    base, headers = f"/api/tenants/{auth['tenant_id']}/snmp-profiles", auth["headers"]
    contents = {
        "version": 1,
        "poll_groups": {
            "fast": {
                "interval_multiplier": 1,
                "scalars": [{"oid": "1.3.6.1.2.1.1.3.0", "name": "uptime", "type": "timeticks"}],
                "tables": [],
            }
        },
        "supplemental_ports": {},
    }
    made = await client.post(
        base, headers=headers, json={"name": "Example", "profile_data": contents}
    )
    assert made.status_code == 201, made.text
    one = f"{base}/{made.json()['id']}"
    # The list leaves the contents out. An editor has to ask for the one it opens.
    listed = (await client.get(base, headers=headers)).json()["profiles"]
    assert all("profile_data" not in p for p in listed)
    assert (await client.get(one, headers=headers)).json()["profile_data"] == contents
    cleared = await client.put(one, headers=headers, json={"description": None, "name": "Other"})
    assert cleared.status_code == 200, cleared.text
    assert (await client.get(one, headers=headers)).json()["profile_data"] == contents
    assert (await client.delete(one, headers=headers)).status_code == 204
    actions = await admin_session.scalars(
        text(
            "SELECT action FROM audit_logs WHERE tenant_id=:t AND user_id=:u "
            "AND resource_type='snmp_template' ORDER BY created_at"
        ),
        {"t": auth["tenant_id"], "u": auth["user_id"]},
    )
    assert list(actions) == [
        "snmp_template_created",
        "snmp_template_updated",
        "snmp_template_deleted",
    ]
