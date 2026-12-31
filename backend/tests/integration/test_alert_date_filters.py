"""The start and end of the time range on an organization's alert list."""

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import text

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def ranges(client, admin_session, auth_headers_factory, create_test_device):
    db = admin_session
    north = await auth_headers_factory(db, role="tenant_admin")
    south = await auth_headers_factory(db, role="viewer")
    tenants = [uuid.UUID(north["tenant_id"]), uuid.UUID(south["tenant_id"])]
    first = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=3)
    ids = {}
    # North fires at minutes 0, 1 and 2. South fires once, at minute 1.
    for who, name, minute in (
        (north, "n0", 0), (north, "n1", 1), (north, "n2", 2), (south, "s1", 1),
    ):  # fmt: skip
        device = await create_test_device(db, uuid.UUID(who["tenant_id"]))
        ids[name] = uuid.uuid4()
        await db.execute(
            text("""INSERT INTO alert_events(id,tenant_id,device_id,status,severity,metric,message,fired_at)
                VALUES(:id,:t,:d,'firing','warning','cpu_load',:m,:at)"""),
            dict(
                id=ids[name],
                t=uuid.UUID(who["tenant_id"]),
                d=device.id,
                m=name,
                at=first + timedelta(minutes=minute),
            ),  # fmt: skip
        )
    await db.commit()
    names = {str(v): k for k, v in ids.items()}

    async def get(who=north, **params):
        return await client.get(
            f"/api/tenants/{who['tenant_id']}/alerts",
            headers=who["headers"],
            params={"order": "oldest", **params},
        )

    async def found(who=north, **params):
        r = await get(who, **params)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == len(body["items"])
        return [names[i["id"]] for i in body["items"]]

    yield dict(north=north, south=south, first=first, get=get, found=found)
    await db.rollback()
    await db.execute(text("DELETE FROM alert_events WHERE tenant_id=ANY(:t)"), dict(t=tenants))
    await db.commit()


def _at(s, minute, zone=UTC):
    return (s["first"] + timedelta(minutes=minute)).astimezone(zone).isoformat()


async def test_a_range_returns_the_alerts_fired_inside_it_ends_included(ranges):
    s = ranges
    assert await s["found"]() == ["n0", "n1", "n2"]
    # Both ends are part of the range: an alert fired exactly at either is in it.
    assert await s["found"](start_date=_at(s, 1)) == ["n1", "n2"]
    assert await s["found"](end_date=_at(s, 1)) == ["n0", "n1"]
    assert await s["found"](start_date=_at(s, 1), end_date=_at(s, 1)) == ["n1"]
    assert await s["found"](start_date=_at(s, 0), end_date=_at(s, 2)) == ["n0", "n1", "n2"]
    # One second inside either end leaves that alert out.
    after = (s["first"] + timedelta(minutes=1, seconds=1)).isoformat()
    before = (s["first"] + timedelta(seconds=59)).isoformat()
    assert await s["found"](start_date=after) == ["n2"]
    assert await s["found"](end_date=before) == ["n0"]
    assert await s["found"](start_date=after, end_date=before) == []
    # The range joins the other filters.
    assert await s["found"](start_date=_at(s, 1), q="n2") == ["n2"]

    # The other organization's alert at the same minute is never in it, and its own range works.
    assert await s["found"](s["south"], start_date=_at(s, 1), end_date=_at(s, 1)) == ["s1"]
    assert await s["found"](s["south"], start_date=_at(s, 2)) == []
    r = await s["get"](s["south"], start_date=_at(s, 0))
    assert [i["tenant_id"] for i in r.json()["items"]] == [s["south"]["tenant_id"]]


async def test_a_time_is_read_in_the_zone_it_names(ranges):
    s = ranges
    # The same instant written three ways finds the same alerts.
    instant = s["first"] + timedelta(minutes=1)
    for written in (
        instant.isoformat(),
        instant.strftime("%Y-%m-%dT%H:%M:%SZ"),
        instant.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat(),
        instant.astimezone(timezone(timedelta(hours=-6))).isoformat(),
    ):
        assert await s["found"](start_date=written) == ["n1", "n2"], written
        assert await s["found"](end_date=written) == ["n0", "n1"], written
    # An empty value is no limit, as before.
    assert await s["found"](start_date="", end_date="") == ["n0", "n1", "n2"]


@pytest.mark.parametrize("name", ["start_date", "end_date"])
@pytest.mark.parametrize(
    "written",
    [
        "yesterday",
        "2026-13-40T00:00:00Z",
        "1798160000",
        # No zone: refused, because guessing one would move the range by hours.
        "2026-12-25T01:09:20",
        "2026-12-25",
    ],
)
async def test_text_that_is_not_a_time_with_a_zone_is_refused_in_words(ranges, name, written):
    s = ranges
    for who in (s["north"], s["south"]):
        r = await s["get"](who, **{name: written})
        assert r.status_code == 422, (written, r.text)
        detail = r.json()["detail"]
        assert name in detail and "zone" in detail and "items" not in r.json(), detail
