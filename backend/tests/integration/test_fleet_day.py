"""The last 24 hours of an organization's devices, from stored summaries and outages."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.services.auth import create_access_token

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_a_day_shows_traffic_and_outages_of_this_organization_alone(
    client, admin_session, create_test_tenant, create_test_device, create_test_user
):
    db = admin_session
    now = datetime.now(UTC)
    quarter = datetime.fromtimestamp(now.timestamp() // 900 * 900, UTC)
    newest = quarter - timedelta(minutes=30)
    mine, other = await create_test_tenant(db), await create_test_tenant(db)
    busy = await create_test_device(db, mine.id, ip_address="192.0.2.1")
    down = await create_test_device(db, mine.id, ip_address="192.0.2.2")
    theirs = await create_test_device(db, other.id, ip_address="192.0.2.3")
    for at in (newest, newest - timedelta(minutes=15), newest - timedelta(days=2)):
        await db.execute(
            text("INSERT INTO traffic_windows VALUES(:b) ON CONFLICT DO NOTHING"), {"b": at}
        )

    async def summary(tenant, device, at, peak, interface="ether1"):
        await db.execute(
            text("""INSERT INTO interface_rollups(bucket,tenant_id,device_id,interface,t0,t1,peak)
                VALUES(:b,:t,:d,:i,:b,:b,:p)"""),
            dict(b=at, t=tenant.id, d=device.id, i=interface, p=peak),
        )

    await summary(mine, busy, newest, 900)
    await summary(mine, busy, newest, 100, "ether2")
    await summary(mine, busy, newest - timedelta(minutes=15), 300)
    await summary(mine, busy, newest - timedelta(days=2), 5000)
    await summary(other, theirs, newest, 700)
    outage = text("""INSERT INTO alert_events(id,tenant_id,device_id,status,severity,metric,fired_at,resolved_at)
        VALUES(gen_random_uuid(),:t,:d,CAST(:s AS text),'critical',CAST(:m AS text),:f,:r)""")
    hour = newest - timedelta(hours=3)
    for tenant, device, state, metric, fired, resolved in (
        (mine, down, "resolved", "offline", hour, hour + timedelta(minutes=30)),
        (mine, down, "firing", "offline", newest, None),
        # Another kind of alert is not an outage.
        (mine, busy, "firing", "cpu_load", hour, None),
        (other, theirs, "firing", "offline", hour, None),
    ):
        await db.execute(
            outage, dict(t=tenant.id, d=device.id, s=state, m=metric, f=fired, r=resolved)
        )
    user = await create_test_user(db, mine.id, role="viewer")
    await db.commit()
    headers = {"Authorization": "Bearer " + create_access_token(user.id, mine.id, "viewer")}

    answer = await client.get(f"/api/tenants/{mine.id}/fleet/day", headers=headers)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    day = {d["id"]: d for d in body["devices"]}
    assert set(day) == {str(busy.id), str(down.id)}
    start = datetime.fromisoformat(body["start"])
    assert start == newest + timedelta(minutes=15) - timedelta(days=1)
    assert day[str(busy.id)]["day"] == "." * 94 + "39"
    # The older, larger reading is outside the day and does not set its scale.
    assert day[str(busy.id)]["peak_bps"] == 900
    assert day[str(down.id)]["peak_bps"] is None
    expected = ["."] * 96
    first = (hour - start) // timedelta(minutes=15)
    expected[first] = expected[first + 1] = expected[95] = "x"
    assert day[str(down.id)]["day"] == "".join(expected)

    refused = await client.get(f"/api/tenants/{other.id}/fleet/day", headers=headers)
    assert refused.status_code in (403, 404)
