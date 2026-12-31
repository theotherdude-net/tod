"""Top talkers through the real API, RLS and the flows:read key scope."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.routers import flows as flow_routes
from app.services import api_key_service

from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
INSERT = text("""INSERT INTO flow_minutes(minute,batch_id,seq,tenant_id,device_id,binding_id,
    binding_revision,in_if,out_if,src,dst,proto,service_port,app,app_source,bytes,packets,
    bytes_estimated,time_estimated)
    VALUES(:minute,gen_random_uuid(),0,:tenant,:device,gen_random_uuid(),1,:in_if,:out_if,
    CAST(:src AS inet),CAST(:dst AS inet),:proto,:port,:app,:app_source,:bytes,:packets,
    :estimated,:guessed)""")


@pytest_asyncio.fixture
async def top(
    test_app, client, admin_session, admin_engine, auth_headers_factory, create_test_device,
    monkeypatch,
):  # fmt: skip
    test_app.include_router(flow_routes.router, prefix="/api")
    _bind_session_factory(monkeypatch, api_key_service, admin_engine)
    db = admin_session
    owner = await auth_headers_factory(db, role="tenant_admin")
    viewer = await auth_headers_factory(db, role="viewer", existing_tenant_id=owner["tenant_id"])
    other = await auth_headers_factory(db, role="tenant_admin")
    device = await create_test_device(db, owner["tenant_id"], ip_address="192.0.2.21")
    second = await create_test_device(db, owner["tenant_id"], ip_address="192.0.2.22")
    theirs = await create_test_device(db, other["tenant_id"], ip_address="192.0.2.21")
    await db.commit()
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    tenants = [uuid.UUID(owner["tenant_id"]), uuid.UUID(other["tenant_id"])]

    async def add(src, dst, bytes, age=5, tenant=owner, dev=device, **kw):
        row = dict(
            minute=now - timedelta(minutes=age), tenant=tenant["tenant_id"], device=dev.id,
            in_if=1, out_if=2, src=src, dst=dst, proto=6, port=443, app="https",
            app_source="port", bytes=bytes, packets=bytes // 100, estimated=None, guessed=False,
        ) | kw  # fmt: skip
        await db.execute(INSERT, row)
        await db.commit()

    async def get(who=owner, tenant=None, **params):
        params.setdefault("device_id", str(device.id))
        return await client.get(
            f"/api/tenants/{tenant or owner['tenant_id']}/flows/top",
            headers=who["headers"],
            params={k: v for k, v in params.items() if v is not None},
        )

    async def items(who=owner, **params):
        r = await get(who, **params)
        assert r.status_code == 200, r.text
        return r.json()["items"]

    async def key(*scopes, who=owner):
        made = await api_key_service.create_api_key(
            db, uuid.UUID(who["tenant_id"]), uuid.UUID(who["user_id"]), "fixture", list(scopes)
        )
        return dict(headers={"Authorization": "Bearer " + made["key"]}, id=made["id"])

    yield dict(
        db=db, owner=owner, viewer=viewer, other=other, device=device, second=second, theirs=theirs,
        now=now, add=add, get=get, items=items, key=key,
    )  # fmt: skip
    await db.rollback()
    for table in ("flow_minutes", "flow_exporters", "audit_logs"):
        await db.execute(
            text(f"DELETE FROM {table} WHERE tenant_id=ANY(:tenants)"), dict(tenants=tenants)
        )
    await db.commit()


async def test_flows_api_isolation(top):
    s = top
    # Both organizations report the same hosts from a device with the same address.
    await s["add"]("198.51.100.7", "203.0.113.1", 1000)
    await s["add"]("198.51.100.7", "203.0.113.1", 77, tenant=s["other"], dev=s["theirs"])
    assert [(i["src"], i["bytes"]) for i in await s["items"]()] == [("198.51.100.7", 1000)]
    assert [i["bytes"] for i in await s["items"](s["viewer"])] == [1000]
    mine = await s["items"](
        s["other"], tenant=s["other"]["tenant_id"], device_id=str(s["theirs"].id)
    )
    assert [i["bytes"] for i in mine] == [77]
    # Another organization's ID is refused, and its device finds nothing here.
    assert (await s["get"](tenant=s["other"]["tenant_id"])).status_code == 403
    assert await s["items"](device_id=str(s["theirs"].id)) == []
    assert (await s["get"](dict(headers={}))).status_code == 401
    # API keys need flows:read. Reading devices or logs is not enough.
    assert (await s["get"](await s["key"]("devices:read", "logs:read"))).status_code == 403
    reader = await s["key"]("flows:read")
    assert [i["bytes"] for i in await s["items"](reader)] == [1000]
    assert (await s["get"](reader, tenant=s["other"]["tenant_id"])).status_code == 403
    # A revoked key fails on the next request.
    assert await api_key_service.revoke_api_key(
        s["db"], uuid.UUID(s["owner"]["tenant_id"]), reader["id"]
    )
    assert (await s["get"](reader)).status_code == 401


async def test_flows_api_groups_and_filters(top):
    s = top
    await s["add"]("198.51.100.7", "203.0.113.1", 1000)
    await s["add"]("198.51.100.7", "203.0.113.1", 500, age=6)  # a second minute
    await s["add"]("198.51.100.7", "203.0.113.2", 300, port=53, proto=17, app="dns")
    await s["add"]("198.51.100.8", "203.0.113.1", 200, port=40000, app="", app_source="")
    await s["add"]("198.51.100.9", "203.0.113.9", 900, in_if=7, out_if=8)
    await s["add"]("198.51.100.7", "203.0.113.1", 5000, age=120)  # outside the default hour
    await s["add"]("198.51.100.7", "203.0.113.1", 9999, dev=s["second"])  # another exporter

    def pairs(found, *names):
        return [tuple(i[n] for n in names) + (i["bytes"],) for i in found]

    assert pairs(await s["items"](by="source"), "src") == [
        ("198.51.100.7", 1800), ("198.51.100.9", 900), ("198.51.100.8", 200),
    ]  # fmt: skip
    assert pairs(await s["items"](by="destination"), "dst") == [
        ("203.0.113.1", 1700), ("203.0.113.9", 900), ("203.0.113.2", 300),
    ]  # fmt: skip
    talks = await s["items"](by="conversation", limit=2)
    assert pairs(talks, "src", "dst", "proto", "service_port") == [
        ("198.51.100.7", "203.0.113.1", 6, 443, 1500),
        ("198.51.100.9", "203.0.113.9", 6, 443, 900),
    ]
    # A name taken from the port is labeled as such. No name is not a name.
    apps = await s["items"](by="application")
    assert pairs(apps, "app", "app_source", "proto", "service_port") == [
        ("https", "port", 6, 443, 2400),
        ("dns", "port", 17, 53, 300),
        ("", "", 6, 40000, 200),
    ]
    assert pairs(await s["items"](by="source", interface=7), "src") == [("198.51.100.9", 900)]
    start = (s["now"] - timedelta(minutes=5)).isoformat()
    found = await s["items"](by="source", **{"from": start})
    assert pairs(found, "src")[0] == ("198.51.100.7", 1300)
    # Without a device the answer is per exporter. Exporters are never added together.
    each = await s["items"](device_id=None)
    assert pairs(each, "device_id") == [(str(s["second"].id), 9999), (str(s["device"].id), 2900)]
    assert (await s["get"](device_id=None, by="source")).status_code == 422


async def test_flows_api_window_and_limit(top):
    s = top
    now = s["now"]
    for params in (
        dict(limit=0),
        dict(limit=101),
        dict(by="port"),
        dict(interface=-1),
        {"from": now.isoformat(), "to": (now - timedelta(minutes=1)).isoformat()},
        {"from": (now - timedelta(days=7, minutes=1)).isoformat()},
        {"from": (now - timedelta(hours=24, minutes=1)).isoformat(), "by": "conversation"},
        {"from": "yesterday"},
        dict(device_id="not-a-device"),
    ):
        assert (await s["get"](**params)).status_code == 422, params
    week = {"from": (now - timedelta(days=7)).isoformat(), "to": now.isoformat()}
    assert (await s["get"](**week)).status_code == 200
    for n in range(30):
        await s["add"](f"198.51.100.{n + 1}", "203.0.113.1", 100 + n)
    assert len(await s["items"]()) == 25
    assert len(await s["items"](limit=100)) == 30
    assert len(await s["items"](limit=3)) == 3


async def test_flows_api_longest_window_ending_now(top):
    s = top
    for longest, by in ((timedelta(days=7), None), (timedelta(hours=24), "conversation")):
        # The longest range with both ends given.
        stop = datetime.now(UTC)
        both = {"from": (stop - longest).isoformat(), "to": stop.isoformat(), "by": by}
        assert (await s["get"](**both)).status_code == 200, both
        # The same range from a client that leaves the end to the server, whose clock
        # reads a moment later than the client's did.
        r = await s["get"](**{"from": (datetime.now(UTC) - longest).isoformat(), "by": by})
        assert r.status_code == 200, (by, r.text)
        # The limit stands: no allowance with both ends given, and none worth a minute.
        stop = datetime.now(UTC)
        over = {"from": (stop - longest - timedelta(seconds=1)).isoformat(), "to": stop.isoformat()}
        assert (await s["get"](**over, by=by)).status_code == 422
        late = {"from": (datetime.now(UTC) - longest - timedelta(minutes=1)).isoformat()}
        assert (await s["get"](**late, by=by)).status_code == 422


async def test_flows_api_coverage(top):
    s = top
    r = (await s["get"]()).json()
    # An exporter that has never reported has no coverage, which is not zero traffic.
    assert r["items"] == [] and r["coverage"] is None
    await s["add"]("198.51.100.7", "203.0.113.1", 1000, estimated=10000)
    await s["add"]("198.51.100.7", "203.0.113.2", 400, estimated=4000, age=9)
    await s["add"](None, None, 250, estimated=2500, port=0, proto=0, app="", app_source="")
    heard = text("""INSERT INTO flow_exporters(tenant_id,device_id,minute,version,rate,
        rate_source,last_seen,missing_packets,missing_flows,awaiting_template,datagrams)
        VALUES(:t,:d,:minute,'ipfix',:rate,:source,:minute,0,:lost,:waiting,10)""")
    mine = dict(t=s["owner"]["tenant_id"], d=s["device"].id, source="exporter")
    for age, rate, lost, waiting in ((9, 5, 2, 3), (5, 10, 10, 0), (300, 10, 999, 999)):
        minute = s["now"] - timedelta(minutes=age)
        await s["db"].execute(
            heard, dict(mine, minute=minute, rate=rate, lost=lost, waiting=waiting)
        )
    await s["db"].commit()
    r = (await s["get"]()).json()
    assert [(i["bytes"], i["bytes_estimated"]) for i in r["items"]] == [(1400, 14000)]
    c = r["coverage"]
    assert (c["exporter"], c["version"], c["rate"], c["rate_source"]) == (
        str(s["device"].id), "ipfix", 10, "exporter",
    )  # fmt: skip
    # Loss is what was counted inside the window, not since the exporter was first heard.
    assert (c["missing_packets"], c["missing_flows"], c["awaiting_template"]) == (0, 12, 3)
    assert c["datagrams"] == 20
    assert (c["total_bytes"], c["other_bytes"]) == (1650, 250)
    assert datetime.fromisoformat(c["first"]) == s["now"] - timedelta(minutes=9)
    assert datetime.fromisoformat(c["last"]) == s["now"] - timedelta(minutes=5)
    # Nothing links a flow interface number to a named interface counter yet.
    assert c["interface"] is None
    assert c["compared_with_interface_counter"] == dict(
        ratio=None, reason="Interface names are not linked to flow interface numbers."
    )
    numbered = (await s["get"](interface=1)).json()["coverage"]
    assert numbered["interface"] == dict(index=1, name=None) and numbered["total_bytes"] == 1650
    # One row without an estimate leaves the group without one: null, never a partial sum.
    await s["add"]("198.51.100.7", "203.0.113.3", 50)
    r = (await s["get"]()).json()
    assert [(i["bytes"], i["bytes_estimated"]) for i in r["items"]] == [(1450, None)]
    # A stated rate of nothing and no stated rate are different answers.
    for source in ("unsampled", ""):
        await s["db"].execute(
            text("UPDATE flow_exporters SET rate=NULL,rate_source=:source"), dict(source=source)
        )
        await s["db"].commit()
        c = (await s["get"]()).json()["coverage"]
        assert (c["rate"], c["rate_source"]) == (None, source)


async def test_flows_api_slow_query_is_refused(top, monkeypatch):
    s = top

    async def slow(db, *_):
        await db.execute(text("SET LOCAL statement_timeout='50ms'"))
        await db.execute(text("SELECT pg_sleep(1)"))

    monkeypatch.setattr(flow_routes, "top", slow)
    r = await s["get"]()
    assert r.status_code == 503 and r.headers["Retry-After"] == "30"
    assert "shorter time range" in r.json()["detail"]


async def test_flows_access_is_audited(top):
    s = top
    await s["add"]("198.51.100.7", "203.0.113.1", 1000)
    reader = await s["key"]("flows:read")
    for who in (s["owner"], s["owner"], s["viewer"], reader):
        assert len(await s["items"](who, by="conversation")) == 1
    audit = text("""SELECT user_id,action,resource_type,details::text FROM audit_logs
        WHERE tenant_id=:t AND action='flows_read' ORDER BY created_at""")
    rows = (await s["db"].execute(audit, dict(t=s["owner"]["tenant_id"]))).all()
    # One row per reader per quarter hour. A key reads as the person who owns it.
    assert [(str(r[0]), r[1], r[2], r[3]) for r in rows] == [
        (s["owner"]["user_id"], "flows_read", "flow_minutes", "{}"),
        (s["viewer"]["user_id"], "flows_read", "flow_minutes", "{}"),
    ]
    everything = await s["db"].execute(
        text("SELECT * FROM audit_logs WHERE tenant_id=:t"), dict(t=s["owner"]["tenant_id"])
    )
    assert "198.51.100.7" not in str(everything.all())
    # A refused read is not recorded as access.
    await s["get"](tenant=s["other"]["tenant_id"])
    await s["get"](limit=0)
    assert (
        len((await s["db"].execute(audit, dict(t=s["owner"]["tenant_id"]))).all()) == 2
        and not (await s["db"].execute(audit, dict(t=s["other"]["tenant_id"]))).all()
    )


async def test_flows_api_estimated_totals_for_a_sampled_exporter(top):
    s = top
    heard = text("""INSERT INTO flow_exporters(tenant_id,device_id,minute,version,rate,
        rate_source,last_seen,datagrams) VALUES(:t,:d,:minute,'sflow5',100,'exporter',:minute,1)""")
    for device in (s["device"], s["second"]):
        await s["db"].execute(
            heard,
            dict(t=s["owner"]["tenant_id"], d=device.id, minute=s["now"] - timedelta(minutes=5)),
        )
    await s["db"].commit()

    async def coverage(device=s["device"]):
        c = (await s["get"](device_id=str(device.id))).json()["coverage"]
        return (
            c["total_bytes"],
            c["total_bytes_estimated"],
            c["other_bytes"],
            c["other_bytes_estimated"],
        )

    async def exporters():
        found = await s["items"](device_id=None)
        return {i["device_id"]: (i["bytes"], i["bytes_estimated"]) for i in found}

    mine, also = str(s["device"].id), str(s["second"].id)
    # Heard from, with nothing stored: no estimate, which is not an estimate of zero.
    assert await coverage() == (0, None, 0, None)
    # Sampled one in 100: every row carries what was sent and what it stands for.
    await s["add"]("198.51.100.7", "203.0.113.1", 1000, estimated=100000)
    await s["add"]("198.51.100.8", "203.0.113.1", 400, estimated=40000, age=9)
    # No remainder yet: the estimated remainder is known to be nothing.
    assert await coverage() == (1400, 140000, 0, 0)
    await s["add"](None, None, 250, estimated=25000, port=0, proto=0, app="", app_source="")
    assert await coverage() == (1650, 165000, 250, 25000)
    assert await exporters() == {mine: (1650, 165000)}

    # A second exporter whose remainder has no estimate: its total has none either, never
    # the sum of the rows that happen to have one. The first exporter's is untouched.
    await s["add"]("198.51.100.7", "203.0.113.1", 700, estimated=70000, dev=s["second"])
    await s["add"](None, None, 90, dev=s["second"], port=0, proto=0, app="", app_source="")
    assert await coverage(s["second"]) == (790, None, 90, None)
    assert await coverage() == (1650, 165000, 250, 25000)
    assert await exporters() == {mine: (1650, 165000), also: (790, None)}

    # One named row without an estimate: no estimated total, and the remainder keeps its own.
    await s["add"]("198.51.100.9", "203.0.113.1", 50)
    assert await coverage() == (1700, None, 250, 25000)
    assert await exporters() == {mine: (1700, None), also: (790, None)}
