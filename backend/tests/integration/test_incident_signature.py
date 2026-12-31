"""The sweep keeps each incident's signature in step with its alerts.

Run as the service login, read as a person of the organization. Two organizations hold the
same devices and alerts, and one gets a different alert so that a leak would show.
"""

from datetime import timedelta

import pytest
from sqlalchemy import text

from app.services import incidents

from .test_incidents import world  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def signed(w, who):
    """Each incident's state and signature as a person of the organization reads them."""
    async with w["people"](str(w[who]["tenant"])) as person:
        assert await person.scalar(text("SELECT current_user")) == "app_user"
        rows = await person.execute(
            text("SELECT state,signature FROM incidents ORDER BY opened_at,title")
        )
        return [tuple(row) for row in rows]


@pytest.fixture
def scene(world, app_session_factory):  # noqa: F811
    world["people"] = app_session_factory
    return world


async def test_the_signature_follows_the_incident_s_alerts_in_each_organization(scene):
    w = scene
    db = w["db"]
    down = {who: await w["fire"](who, "router", "offline") for who in "ab"}
    assert await w["sweep"]() == 2
    assert await signed(w, "a") == await signed(w, "b") == [("open", ["device_offline"])]

    # A failed check and a load alert join in the first, rising errors in the second.
    check = await db.scalar(
        text("""INSERT INTO checks(tenant_id,name,kind,target,device_id)
            VALUES(:t,'web','http','https://192.0.2.1/',:d) RETURNING id"""),
        dict(t=w["a"]["tenant"], d=w["a"]["router"]),
    )
    await db.commit()
    failed = await w["fire"]("a", "router", f"check:{check}", 1)
    await w["fire"]("a", "router", "cpu_load", 2)
    errors = await w["fire"]("b", "router", "link_errors_rising", 1)
    assert await w["sweep"](2) == 3
    assert await signed(w, "a") == [("open", ["device_offline", "check_failed:http"])]
    assert await signed(w, "b") == [("open", ["device_offline", "errors_rising"])]

    # Recovered: the signature is what the incident looked like, and it stays.
    for alert, who in ((down["a"], "a"), (failed, "a"), (down["b"], "b"), (errors, "b")):
        await w["resolve"](alert, 3)
    await db.execute(
        text("UPDATE alert_events SET status='resolved',resolved_at=:at WHERE metric='cpu_load'"),
        dict(at=w["now"] + timedelta(minutes=3)),
    )
    await db.commit()
    await w["sweep"](3)
    assert await signed(w, "a") == [("recovered", ["device_offline", "check_failed:http"])]
    assert await signed(w, "b") == [("recovered", ["device_offline", "errors_rising"])]
    await w["sweep"](30)
    assert await signed(w, "a") == [("closed", ["device_offline", "check_failed:http"])]
    assert await signed(w, "b") == [("closed", ["device_offline", "errors_rising"])]


async def test_an_incident_recovered_when_first_seen_has_its_signature(scene):
    w = scene
    for who in "ab":
        alert = await w["fire"](who, "switch", "link_flapping")
        await w["resolve"](alert, 1)
    await w["fire"]("b", "router", "cpu_load", 1)
    assert await w["sweep"](2) == 3
    assert await signed(w, "a") == [("recovered", ["flapping"])]
    # An incident whose alerts say nothing has an empty signature, not a missing one.
    assert await signed(w, "b") == [("recovered", ["flapping"]), ("open", [])]


async def test_alerts_are_attached_even_when_no_signature_can_be_written(scene, monkeypatch):
    w = scene

    def broken(alerts):
        raise RuntimeError("no signature")

    working = incidents.signals
    monkeypatch.setattr(incidents, "signals", broken)
    for who in "ab":
        await w["fire"](who, "router", "offline")
    assert await w["sweep"]() == 2
    assert await signed(w, "a") == await signed(w, "b") == [("open", [])]
    monkeypatch.setattr(incidents, "signals", working)
    # The next change to the incident writes it.
    for who in "ab":
        await w["fire"](who, "router", "link_flapping", 1)
    assert await w["sweep"](1) == 2
    assert (
        await signed(w, "a") == await signed(w, "b") == [("open", ["device_offline", "flapping"])]
    )
