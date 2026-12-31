"""Loss TOD counted, carried in the two answers an API key may already read."""

from datetime import timedelta

import pytest
from sqlalchemy import text

from .test_flows_api import top  # noqa: F401
from .test_telemetry_events_api import logs  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
GAP = text("""INSERT INTO ingest_gaps
    (kind,tenant_id,device_id,stream,started_at,ended_at,dropped_samples,reason)
    VALUES(:kind,:tenant,:device,:stream,:start,:start,:n,:reason)""")
KEYS = {"source", "dropped", "reason", "scope", "device_id", "from", "to"}


async def fill(s, rows):
    """Gaps for both organizations: `mine`, `second` and `theirs` name the fixture's devices."""
    devices = dict(mine=s["device"].id, second=s["second"].id, theirs=s["theirs"].id, org=None)
    for who, device, kind, stream, hours, n, reason in rows:
        # `nobody` is loss the collector could give to no organization.
        tenant = None if who == "nobody" else s[who]["tenant_id"]
        row = dict(tenant=tenant, device=devices[device], kind=kind, stream=stream)
        start = s["now"] - timedelta(hours=hours)
        await s["db"].execute(GAP, dict(row, start=start, n=n, reason=reason))
    await s["db"].commit()


async def empty(s):
    tenants = [s["owner"]["tenant_id"], s["other"]["tenant_id"]]
    await s["db"].execute(
        text("""DELETE FROM ingest_gaps WHERE CAST(tenant_id AS text)=ANY(:tenants)
            OR (tenant_id IS NULL AND reason='fixture_nobody')"""),
        dict(tenants=tenants),
    )
    await s["db"].commit()


def told(reply):
    assert reply.status_code == 200, reply.text
    gaps = reply.json()["gaps"]
    assert all(set(g) == KEYS for g in gaps), gaps
    return [(g["source"], g["dropped"], g["scope"], g["device_id"]) for g in gaps]


async def test_stored_events_carry_the_loss_of_the_device_and_window_asked_for(logs, client):  # noqa: F811
    s = logs
    mine, second, theirs = (str(s[d].id) for d in ("device", "second", "theirs"))
    await fill(
        s,
        (
            ("owner", "mine", "collector_drop", "syslog", 1, 5, "rate_limit"),
            ("owner", "second", "collector_drop", "syslog", 2, 7, "overload"),
            ("owner", "org", "storage_limit", "trap", 3, 11, "storage_limit"),
            # Flow loss belongs to the flow answer, and older loss to a longer window.
            ("owner", "mine", "collector_drop", "flow", 1, 9, "key_share"),
            ("owner", "mine", "consumer_drop", "trap", 30, 3, "invalid"),
            ("other", "theirs", "collector_drop", "syslog", 1, 13, "rate_limit"),
            ("other", "org", "storage_limit", "syslog", 2, 17, "storage_limit"),
            ("nobody", "org", "collector_drop", "syslog", 1, 19, "fixture_nobody"),
            # A period that has not begun is not loss in any range that ends now.
            ("owner", "mine", "collector_drop", "syslog", -1, 23, "rate_limit"),
        ),
    )
    own, whole = ("syslog", 5, "exporter", mine), ("trap", 11, "organization", None)
    try:
        # One device: its own loss and the organization's, never another device's.
        assert told(await s["get"](device_id=mine)) == [own, whole]
        assert told(await s["get"](device_id=second)) == [("syslog", 7, "exporter", second), whole]
        # No device: only what belongs to the whole organization.
        assert told(await s["get"]()) == [whole]
        assert told(await s["get"](site_id=str(s["site"]))) == [whole]
        # The source filter and the time range apply to loss as they do to events.
        assert told(await s["get"](device_id=mine, source="trap")) == [whole]
        assert told(await s["get"](device_id=mine, source="syslog")) == [own]
        early = (s["now"] - timedelta(hours=48)).isoformat()
        assert told(await s["get"](device_id=mine, **{"from": early})) == [
            own,
            whole,
            ("trap", 3, "exporter", mine),
        ]
        before = (s["now"] - timedelta(minutes=90)).isoformat()
        assert told(await s["get"](device_id=mine, to=before)) == [whole]
        # A key and a viewer see what the owner sees.
        for who in (await s["key"]("logs:read"), s["viewer"]):
            assert told(await s["get"](who, device_id=mine)) == [own, whole]
        # The other organization sees its own, and naming our device gains it nothing.
        other = s["other"]
        other_whole = ("syslog", 17, "organization", None)
        assert told(await s["get"](other, other["tenant_id"], device_id=theirs)) == [
            ("syslog", 13, "exporter", theirs),
            other_whole,
        ]
        assert told(await s["get"](other, other["tenant_id"], device_id=mine)) == [other_whole]
        assert told(await s["get"](other, other["tenant_id"])) == [other_whole]
        assert (await s["get"](other, device_id=mine)).status_code in (403, 404)
        their_key = await s["key"]("logs:read", who=other)
        assert told(await s["get"](their_key, other["tenant_id"], device_id=mine)) == [other_whole]
        assert (await s["get"](their_key, device_id=mine)).status_code in (403, 404)
        # The sources answer, for people signed in, leaves out the period not yet begun too.
        listed = await client.get(
            f"/api/tenants/{s['owner']['tenant_id']}/telemetry/sources",
            headers=s["owner"]["headers"],
            params=dict(device_id=mine),
        )
        assert listed.status_code == 200, listed.text
        assert sorted(g["dropped"] for g in listed.json()["gaps"]) == [5, 9, 11]
        # At most 50, newest first.
        more = [("owner", "org", "collector_drop", "syslog", 4, n, "overload") for n in range(60)]
        await fill(s, more)
        many = told(await s["get"](device_id=mine))
        assert len(many) == 50 and many[:2] == [own, whole]
    finally:
        await empty(s)


async def test_top_talkers_carry_the_flow_loss_of_the_exporter_and_window_asked_for(top):  # noqa: F811
    s = top
    mine, second, theirs = (str(s[d].id) for d in ("device", "second", "theirs"))
    await fill(
        s,
        (
            ("owner", "mine", "collector_drop", "flow", 0.2, 5, "key_share"),
            ("owner", "second", "collector_drop", "flow", 0.3, 7, "rate_limit"),
            ("owner", "org", "storage_limit", "flow", 0.5, 11, "storage_limit"),
            # Log loss belongs to the log answer, and older loss to a longer window.
            ("owner", "mine", "collector_drop", "syslog", 0.2, 9, "rate_limit"),
            ("owner", "mine", "collector_drop", "flow", 3, 3, "overload"),
            ("other", "theirs", "collector_drop", "flow", 0.2, 13, "rate_limit"),
            ("other", "org", "storage_limit", "flow", 0.3, 17, "storage_limit"),
            ("nobody", "org", "collector_drop", "flow", 0.2, 19, "fixture_nobody"),
        ),
    )
    own, whole = ("flow", 5, "exporter", mine), ("flow", 11, "organization", None)
    try:
        # One exporter: its own loss and the organization's, never another exporter's.
        assert told(await s["get"]()) == [own, whole]
        assert told(await s["get"](device_id=second)) == [("flow", 7, "exporter", second), whole]
        assert told(await s["get"](by="application")) == [own, whole]
        # No exporter: only what belongs to the whole organization.
        assert told(await s["get"](device_id=None)) == [whole]
        early = (s["now"] - timedelta(hours=6)).isoformat()
        assert told(await s["get"](**{"from": early})) == [
            own,
            whole,
            ("flow", 3, "exporter", mine),
        ]
        # A key and a viewer see what the owner sees.
        for who in (await s["key"]("flows:read"), s["viewer"]):
            assert told(await s["get"](who)) == [own, whole]
        # The other organization sees its own, and naming our exporter gains it nothing.
        other = s["other"]
        other_whole = ("flow", 17, "organization", None)
        assert told(await s["get"](other, other["tenant_id"], device_id=theirs)) == [
            ("flow", 13, "exporter", theirs),
            other_whole,
        ]
        assert told(await s["get"](other, other["tenant_id"], device_id=mine)) == [other_whole]
        assert (await s["get"](other, device_id=mine)).status_code in (403, 404)
        their_key = await s["key"]("flows:read", who=other)
        assert told(await s["get"](their_key, other["tenant_id"], device_id=mine)) == [other_whole]
        assert (await s["get"](their_key, device_id=mine)).status_code in (403, 404)
        # The existing parts of the answer are still there.
        assert {"items", "coverage", "gaps"} <= set((await s["get"]()).json())
    finally:
        await empty(s)
