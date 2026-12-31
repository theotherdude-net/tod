"""A device without its own position stands where its site does."""

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


async def _site(session, tenant, latitude, longitude):
    return await session.scalar(
        text(
            "INSERT INTO sites(tenant_id,name,latitude,longitude) "
            "VALUES(:t,'Tower ' || gen_random_uuid(),:lat,:lon) RETURNING id"
        ),
        {"t": tenant, "lat": latitude, "lon": longitude},
    )


async def test_devices_take_the_position_of_their_site(
    client, auth_headers_factory, admin_session, create_test_device
):
    auth = await auth_headers_factory(admin_session)
    other = await auth_headers_factory(admin_session)
    tenant = auth["tenant_id"]
    tower = await _site(admin_session, tenant, 39.1, -94.5)
    half = await _site(admin_session, tenant, 39.1, None)
    foreign = await _site(admin_session, other["tenant_id"], 1, 1)
    places = {
        "own": (tower, 10, 20),
        "from-site": (tower, None, None),
        # Half a position is none, so the site's is used whole.
        "half-own": (tower, 10, None),
        "half-site": (half, None, None),
        "no-site": (None, None, None),
    }
    for name, (site, latitude, longitude) in places.items():
        device = await create_test_device(admin_session, tenant, hostname=name, status="offline")
        await admin_session.execute(
            text("UPDATE devices SET site_id=:s,latitude=:lat,longitude=:lon WHERE id=:d"),
            {"s": site, "lat": latitude, "lon": longitude, "d": device.id},
        )
    lone = await create_test_device(admin_session, other["tenant_id"], hostname="other")
    await admin_session.execute(
        text("UPDATE devices SET site_id=:s WHERE id=:d"), {"s": foreign, "d": lone.id}
    )
    await admin_session.commit()

    fleet = (
        await client.get(f"/api/tenants/{tenant}/fleet/summary", headers=auth["headers"])
    ).json()
    shown = {d["hostname"]: (d["latitude"], d["longitude"]) for d in fleet}
    assert shown["own"] == (10, 20)
    assert shown["from-site"] == shown["half-own"] == (39.1, -94.5)
    mapped = [name for name, place in shown.items() if None not in place]
    assert sorted(mapped) == ["from-site", "half-own", "own"]

    # The page compares this count with what it drew, and reads the fleet again when they differ.
    status = (
        await client.get(f"/api/fleet/map-status?tenant_id={tenant}", headers=auth["headers"])
    ).json()
    assert status["mapped"] == 3 and len(status["exceptions"]) == 3

    root = await auth_headers_factory(admin_session, role="super_admin")
    everywhere = (await client.get("/api/fleet/map-status", headers=root["headers"])).json()
    ids = {d["id"] for d in fleet if d["hostname"] in mapped}
    assert ids <= set(everywhere["exceptions"]) and everywhere["mapped"] >= 4
