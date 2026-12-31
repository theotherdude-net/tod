"""Service checks: who may define them, what a target may be, and the limits."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.routers import checks as check_routes
from app.services import api_key_service

from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
PING = dict(name="gateway", kind="ping", target="192.0.2.1")


@pytest_asyncio.fixture
async def api(
    test_app, client, admin_session, admin_engine, auth_headers_factory, create_test_device,
    monkeypatch,
):  # fmt: skip
    test_app.include_router(check_routes.router, prefix="/api")
    _bind_session_factory(monkeypatch, api_key_service, admin_engine)
    db = admin_session
    owner = await auth_headers_factory(db, role="tenant_admin")
    people = {
        role: await auth_headers_factory(db, role=role, existing_tenant_id=owner["tenant_id"])
        for role in ("viewer", "operator")
    }
    other = await auth_headers_factory(db, role="tenant_admin")
    device = await create_test_device(db, owner["tenant_id"], ip_address="192.0.2.21")
    theirs = await create_test_device(db, other["tenant_id"], ip_address="192.0.2.21")
    agents = {}
    for name, who in (("mine", owner), ("theirs", other), ("revoked", owner)):
        agents[name] = await db.scalar(
            text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,digest,revoked_at)
                VALUES(:t,:label,60,:digest,:gone) RETURNING id"""),
            dict(t=who["tenant_id"], label=name, digest=uuid.uuid4().hex * 2,
                 gone=datetime.now(UTC) if name == "revoked" else None),
        )  # fmt: skip
    await db.commit()
    tenants = [owner["tenant_id"], other["tenant_id"]]
    base = f"/api/tenants/{owner['tenant_id']}/checks"

    async def call(method, path="", who=owner, tenant=None, **kw):
        url = f"/api/tenants/{tenant}/checks" if tenant else base
        return await client.request(method, url + path, headers=who["headers"], **kw)

    async def make(who=owner, **more):
        return await call("POST", who=who, json=PING | more)

    async def key(*scopes):
        made = await api_key_service.create_api_key(
            db, uuid.UUID(owner["tenant_id"]), uuid.UUID(owner["user_id"]), "fixture", list(scopes)
        )
        return dict(headers={"Authorization": "Bearer " + made["key"]})

    yield dict(
        db=db, owner=owner, other=other, device=device, theirs=theirs, agents=agents, call=call,
        make=make, key=key, **people,
    )  # fmt: skip
    await db.rollback()
    for table in ("check_results", "checks", "remote_agents", "audit_logs"):
        await db.execute(text(f"DELETE FROM {table} WHERE tenant_id=ANY(:t)"), dict(t=tenants))
    await db.commit()


async def test_only_an_admin_in_person_writes_and_every_write_is_audited(api):
    a = api
    for who in (a["viewer"], a["operator"]):
        assert (await a["make"](who)).status_code == 403
    # A key never writes a check, whatever it may read.
    reader = await a["key"]("alerts:read", "devices:read", "devices:write", "alerts:write")
    assert (await a["make"](reader)).status_code == 403
    made = await a["make"](device_id=str(a["device"].id))
    assert made.status_code == 201, made.text
    check = made.json()
    assert check | dict(id=0, created_at=0, updated_at=0) == dict(
        id=0, name="gateway", kind="ping", target="192.0.2.1", port=None, options={},
        interval_s=60, timeout_s=5, from_server=True, agents=[], failing_after=2, min_vantages=1,
        device_id=str(a["device"].id), enabled=True, created_at=0, updated_at=0,
    )  # fmt: skip
    path = "/" + check["id"]
    assert (await a["make"]()).status_code == 409
    for who in (a["viewer"], a["operator"], reader):
        assert (await a["call"]("PUT", path, who, json=PING)).status_code == 403
        assert (await a["call"]("DELETE", path, who)).status_code == 403
    changed = await a["call"]("PUT", path, json=PING | dict(interval_s=30, enabled=False))
    assert changed.status_code == 200 and changed.json()["interval_s"] == 30
    assert changed.json()["device_id"] is None and not changed.json()["enabled"]
    assert (await a["call"]("DELETE", path)).status_code == 204
    assert (await a["call"]("DELETE", path)).status_code == 404
    assert (await a["call"]("PUT", path, json=PING)).status_code == 404
    await a["db"].rollback()
    actions = await a["db"].execute(
        text("""SELECT action,resource_id FROM audit_logs WHERE tenant_id=:t AND user_id=:u
            AND action LIKE 'check_%' ORDER BY created_at"""),
        dict(t=a["owner"]["tenant_id"], u=a["owner"]["user_id"]),
    )
    assert [tuple(r) for r in actions.all()] == [
        ("check_created", check["id"]), ("check_changed", check["id"]), ("check_deleted", check["id"]),
    ]  # fmt: skip


async def test_checks_stay_inside_their_organization(api):
    a = api
    mine = (await a["make"]()).json()
    theirs = await a["make"](a["other"])
    assert theirs.status_code == 403
    made = await a["call"]("POST", who=a["other"], tenant=a["other"]["tenant_id"], json=PING)
    assert made.status_code == 201
    listed = (await a["call"]("GET", who=a["viewer"])).json()["items"]
    assert [c["id"] for c in listed] == [mine["id"]]
    # Another organization cannot read, change or delete it, by either address.
    foreign = dict(who=a["other"], tenant=a["other"]["tenant_id"])
    assert (await a["call"]("GET", who=a["other"])).status_code == 403
    for method in ("PUT", "DELETE"):
        r = await a["call"](method, "/" + mine["id"], json=PING, **foreign)
        assert r.status_code == 404
    assert (await a["call"]("GET", f"/{mine['id']}/results", **foreign)).status_code == 404
    # Nor can a check name another organization's device or agent, or a revoked agent.
    assert (await a["make"](name="x", device_id=str(a["theirs"].id))).status_code == 404
    for agent in ("theirs", "revoked"):
        r = await a["make"](name="x", agents=[str(a["agents"][agent])])
        assert r.status_code == 404, agent
    ok = await a["make"](name="x", from_server=False, agents=[str(a["agents"]["mine"])])
    assert ok.status_code == 201 and ok.json()["agents"] == [str(a["agents"]["mine"])]
    # Reading by key needs both scopes.
    for scopes, status in ((("alerts:read",), 403), (("devices:read",), 403),
                           (("alerts:read", "devices:read"), 200)):  # fmt: skip
        reader = await a["key"](*scopes)
        assert (await a["call"]("GET", who=reader)).status_code == status, scopes
        assert (await a["call"]("GET", f"/{mine['id']}/results", who=reader)).status_code == status
    # Deleting the device keeps the check and forgets the device.
    tied = (await a["make"](name="tied", device_id=str(a["device"].id))).json()
    await a["db"].execute(text("DELETE FROM devices WHERE id=:d"), dict(d=tied["device_id"]))
    await a["db"].commit()
    kept = {c["name"]: c for c in (await a["call"]("GET")).json()["items"]}
    assert kept["tied"]["device_id"] is None


@pytest.mark.parametrize(
    "body",
    [
        dict(kind="snmp"),
        dict(name=""),
        dict(name="x" * 101),
        dict(interval_s=29),
        dict(interval_s=3601),
        dict(timeout_s=0),
        dict(timeout_s=11),
        dict(failing_after=0),
        dict(failing_after=11),
        dict(min_vantages=0),
        dict(min_vantages=2),  # more than the places that run it
        dict(from_server=False),  # nowhere to run
        dict(agents=["not-a-uuid"]),
        dict(extra="field"),
        dict(options=dict(anything=1)),
        dict(port=443),  # a ping has no port
        dict(target=""),
        dict(target="127.0.0.1"),
        dict(target="::1"),
        dict(target="::ffff:127.0.0.1"),
        dict(target="169.254.169.254"),
        dict(target="0.0.0.0"),
        dict(target="224.0.0.1"),
        dict(target="localhost"),
        dict(target="postgres"),  # one label resolves inside the service network
        dict(target="db.localhost"),
        dict(target="bad_name.example"),
        dict(target="127.1"),  # not an address to the parser, loopback to a resolver
        dict(target="0x7f.1"),
        dict(target="router.0x10"),
        dict(target="example.123"),
        dict(target="2130706433"),
        dict(target="fe80::1%eth0"),
        dict(target="bücher.example"),
        dict(target="127.0.1"),
        dict(target="10.1"),
        dict(target="0177.0.0.1"),
        dict(target="127.0.0.1."),
        dict(target="::127.0.0.1"),
        dict(target="64:ff9b::7f00:1"),
        dict(target="2002:7f00:1::1"),
        dict(target="0.0.0.1"),
        dict(target="255.255.255.255"),
        dict(target="fd00:ec2::254"),
        dict(target="100.100.100.200"),
        dict(target="168.63.129.16"),
        dict(target="192.0.0.192"),
        dict(target="64:ff9b:1::7f00:1"),
        dict(target="2001:db8::5efe:7f00:1"),
        dict(target="2001:db8::1%eth0"),
        dict(target="localhost.localdomain"),
        dict(target=" router.example.net"),
        dict(kind="dns", target="www.example.com", options=dict(server="2001:db8::53%eth0")),
        dict(kind="http", target="http://example.com#@127.0.0.1/"),
        dict(kind="http", target="http://exa\tmple.com/"),
        dict(kind="http", target=" http://example.com/"),
        dict(kind="http", target="http://example.com:0/"),
        dict(kind="http", target="http://example.com/\r\nHost: x"),
        dict(kind="http", target="http://[::1"),
        dict(kind="http", target="http://0177.0.0.1/"),
        dict(kind="http", target="http://127.1/"),
        dict(kind="http", target="http://0x7f.0.0.1/"),
        dict(kind="http", target="http://www.example.com\\@127.0.0.1/"),
        dict(target="a..example"),
        dict(target="example.com/path"),
        dict(target="x" * 64 + ".example"),
        dict(kind="traceroute", target="edge.example.net"),  # the server cannot run one
        dict(kind="tcp"),  # needs a port
        dict(kind="tcp", port=0),
        dict(kind="tcp", port=65536),
        dict(kind="dns", target="www.example.com"),  # needs a server
        dict(kind="dns", target="www.example.com", options=dict(server="ns.example.com")),
        dict(kind="dns", target="www.example.com", options=dict(server="127.0.0.1")),
        dict(kind="dns", target="www.example.com", options=dict(server="192.0.2.53", record="ANY")),
        dict(kind="http", target="www.example.com"),  # needs a URL
        dict(kind="http", target="ftp://www.example.com/"),
        dict(kind="http", target="http://user:secret@www.example.com/"),
        dict(kind="http", target="http://127.0.0.1/"),
        dict(kind="http", target="http://[::1]/"),
        dict(kind="http", target="http://localhost:8000/"),
        dict(kind="http", target="http://api/"),
        dict(kind="http", target="https://www.example.com/", port=8443),  # the port is in the URL
        dict(kind="http", target="https://www.example.com/", options=dict(method="POST")),
        dict(kind="http", target="https://www.example.com/", options=dict(match="x" * 201)),
        dict(kind="http", target="https://www.example.com/", options=dict(status=99)),
        dict(kind="http", target="https://www.example.com/" + "x" * 2048),
        dict(kind="certificate", target="www.example.com", options=dict(warn_days=0)),
    ],
)
async def test_a_bad_check_is_refused(api, body):
    r = await api["make"](**body)
    assert r.status_code in (403, 422), (body, r.status_code, r.text)
    assert (await api["call"]("GET")).json()["items"] == []


@pytest.mark.parametrize(
    "body,stored",
    [
        (dict(target="2001:db8::1"), dict(target="2001:db8::1")),
        (dict(target="Router.Example."), dict(target="router.example")),
        (dict(target="xn--bcher-kva.example"), dict(target="xn--bcher-kva.example")),
        (dict(target="host-1.example.net1"), dict(target="host-1.example.net1")),
        (dict(kind="tcp", target="192.0.2.9", port=8291), dict(port=8291)),
        (
            dict(kind="dns", target="www.example.com", options=dict(server="192.0.2.53")),
            dict(options=dict(server="192.0.2.53", record="A")),
        ),
        (
            dict(
                kind="dns", target="example.com", options=dict(server="2001:db8::53", record="MX")
            ),
            dict(options=dict(server="2001:db8::53", record="MX")),
        ),
        (
            dict(kind="http", target="https://www.example.com:8443/health?x=1"),
            dict(options=dict(method="GET"), port=None),
        ),
        (
            dict(kind="http", target="HTTP://EXAMPLE.COM./Health"),
            dict(target="http://example.com/Health"),
        ),
        (
            dict(kind="http", target="http://[2001:DB8::80]:8080"),
            dict(target="http://[2001:db8::80]:8080/"),
        ),
        (dict(kind="http", target="http://example.com:/"), dict(target="http://example.com/")),
        (
            dict(
                kind="http",
                target="http://192.0.2.80/",
                options=dict(method="HEAD", status=204, match="ok"),
            ),
            dict(options=dict(method="HEAD", status=204, match="ok")),
        ),
        (
            dict(kind="certificate", target="www.example.com"),
            dict(port=443, options=dict(warn_days=14)),
        ),
        (
            dict(
                kind="certificate", target="mail.example.com", port=993, options=dict(warn_days=30)
            ),
            dict(port=993, options=dict(warn_days=30)),
        ),
    ],
)
async def test_a_good_check_is_stored_with_its_defaults(api, body, stored):
    r = await api["make"](**body)
    assert r.status_code == 201, (body, r.text)
    got = r.json()
    assert {k: got[k] for k in stored} == stored


async def test_the_server_is_not_given_a_kind_it_cannot_run(api):
    """A remote poller can be given one. What it last said it can run does not refuse it."""
    agent = str(api["agents"]["mine"])
    trace = dict(kind="traceroute", target="edge.example.net")
    words = (
        "The TOD server and the supplied remote poller cannot run traceroute checks. "
        "Choose a different check type."
    )
    for places in (dict(), dict(agents=[agent])):
        refused = await api["make"](**trace, **places)
        assert (refused.status_code, refused.json()["detail"]) == (422, words), places
    await api["db"].execute(
        text("""UPDATE remote_agents SET capabilities='["http"]' WHERE id=:id"""), dict(id=agent)
    )
    await api["db"].commit()
    made = await api["make"](**trace, from_server=False, agents=[agent])
    assert made.status_code == 201, made.text
    # Adding the server to it afterwards is refused, and the check stays as it was.
    path, body = "/" + made.json()["id"], PING | trace | dict(agents=[agent])
    changed = await api["call"]("PUT", path, json=body)
    assert (changed.status_code, changed.json()["detail"]) == (422, words)
    (kept,) = (await api["call"]("GET")).json()["items"]
    assert (kept["kind"], kept["from_server"]) == ("traceroute", False)
    # Every kind the server lists is still accepted for it.
    assert (await api["call"]("PUT", path, json=PING | dict(agents=[agent]))).status_code == 200


async def test_limits_per_organization_and_per_agent(api):
    a = api
    agent = a["agents"]["mine"]
    fill = text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents)
        SELECT :t,'fill-'||n,'ping','192.0.2.1',n>99,CASE WHEN n>99 THEN '{}'::uuid[]
            ELSE ARRAY[CAST(:agent AS uuid)] END FROM generate_series(1,199) n""")
    await a["db"].execute(fill, dict(t=a["owner"]["tenant_id"], agent=agent))
    await a["db"].commit()
    # The agent already runs 99: one more is its last.
    assert (await a["make"](name="a100", agents=[str(agent)])).status_code == 201
    full = await a["make"](name="a101", agents=[str(agent)])
    assert full.status_code == 409 and "200" in full.json()["detail"]
    await a["db"].execute(text("DELETE FROM checks WHERE name='fill-150'"))
    await a["db"].commit()
    over = await a["make"](name="a101", agents=[str(agent)])
    assert over.status_code == 409 and "100" in over.json()["detail"]
    assert (await a["make"](name="s200")).status_code == 201
    # Changing a check does not count it twice, and cannot move it onto a full agent.
    last = {c["name"]: c for c in (await a["call"]("GET")).json()["items"]}["s200"]
    assert (
        await a["call"]("PUT", "/" + last["id"], json=PING | dict(name="s200"))
    ).status_code == 200
    moved = await a["call"](
        "PUT", "/" + last["id"], json=PING | dict(name="s200", agents=[str(agent)])
    )
    assert moved.status_code == 409


async def test_results_are_read_newest_first_and_stay_small(api):
    a = api
    check = (await a["make"]()).json()
    now = datetime.now(UTC).replace(microsecond=0)
    add = text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state,latency_ms,
        loss_pct,detail) VALUES(:at,:t,:c,:v,:state,:ms,:loss,CAST(:detail AS jsonb))""")
    row = dict(t=a["owner"]["tenant_id"], c=check["id"], v=None, ms=1.5, loss=0, detail="{}")
    for age, state, vantage in (
        (3, "ok", None),
        (2, "fail", a["agents"]["mine"]),
        (1, "error", None),
    ):
        await a["db"].execute(
            add, row | dict(at=now - timedelta(minutes=age), state=state, v=vantage)
        )
    await a["db"].commit()
    got = (await a["call"]("GET", f"/{check['id']}/results", who=a["viewer"])).json()["items"]
    assert [(r["state"], r["vantage_id"]) for r in got] == [
        ("error", None), ("fail", str(a["agents"]["mine"])), ("ok", None),
    ]  # fmt: skip
    assert got[2] | dict(at=0) == dict(
        at=0, vantage_id=None, state="ok", latency_ms=1.5, loss_pct=0, detail={}
    )
    limited = await a["call"]("GET", f"/{check['id']}/results", params=dict(limit=2))
    assert len(limited.json()["items"]) == 2
    assert (
        await a["call"]("GET", f"/{check['id']}/results", params=dict(limit=501))
    ).status_code == 422
    # The database refuses a detail over 4 KB and a state it does not know.
    for bad in (dict(detail='{"x":"' + "y" * 4096 + '"}'), dict(state="down")):
        with pytest.raises(DBAPIError):
            await a["db"].execute(add, row | dict(at=now, state="ok") | bad)
        await a["db"].rollback()
    # Results go with their check.
    assert (await a["call"]("DELETE", "/" + check["id"])).status_code == 204
    left = await a["db"].scalar(
        text("SELECT count(*) FROM check_results WHERE check_id=:c"), dict(c=check["id"])
    )
    assert left == 0


async def reported(api, check, place, *states):
    """Results one place sent, newest first, a minute apart."""
    for n, state in enumerate(states):
        await api["db"].execute(
            text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state,latency_ms)
                VALUES(now()-make_interval(secs => :age),:t,:c,:v,:state,12.5)"""),
            dict(age=5 + 60 * n, t=api["owner"]["tenant_id"], c=check, v=place, state=state),
        )
    await api["db"].commit()


async def test_the_list_says_what_each_place_reports(api):
    mine = api["agents"]["mine"]
    both = (await api["make"](agents=[str(mine)], min_vantages=2)).json()["id"]
    off = (await api["make"](name="off", enabled=False)).json()["id"]
    quiet = (await api["make"](name="quiet")).json()["id"]
    await reported(api, both, None, "fail", "fail", "ok")
    await reported(api, both, mine, "ok", "fail")
    await reported(api, off, None, "fail", "fail")
    listed = await api["call"]("GET", who=api["viewer"])
    assert listed.status_code == 200
    by_id = {item["id"]: item["verdict"] for item in listed.json()["items"]}
    assert by_id[off] is None
    assert by_id[quiet]["state"] == "unknown" and by_id[quiet]["since"] is None
    assert by_id[quiet]["places"] == [
        dict(id=None, name="TOD server", state="silent", latest=None, at=None, latency_ms=None,
             failures=0)
    ]  # fmt: skip
    got = by_id[both]
    # One of two places is failing, and two were asked for.
    assert got["state"] == "partial" and got["since"] is not None
    assert [
        (p["id"], p["name"], p["state"], p["latest"], p["failures"]) for p in got["places"]
    ] == [
        (None, "TOD server", "failing", "fail", 2),
        (str(mine), "mine", "passing", "ok", 0),
    ]
    assert got["places"][0]["latency_ms"] == 12.5 and got["places"][0]["at"]
    # The other organization's list carries none of this.
    theirs = await api["call"]("GET", who=api["other"], tenant=api["other"]["tenant_id"])
    assert theirs.json()["items"] == []


async def test_places_say_which_kinds_they_can_run(api):
    await api["db"].execute(
        text("""UPDATE remote_agents SET capabilities='["http","tcp"]' WHERE id=:id"""),
        dict(id=api["agents"]["mine"]),
    )
    never = await api["db"].scalar(
        text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,digest)
            VALUES(:t,'older',60,:digest) RETURNING id"""),
        dict(t=api["owner"]["tenant_id"], digest=uuid.uuid4().hex * 2),
    )
    await api["db"].commit()
    got = await api["call"]("GET", "/places", who=api["viewer"])
    assert got.status_code == 200
    assert got.json()["items"] == [
        dict(id=None, name="TOD server", kinds=["ping", "dns", "http", "tcp", "certificate"]),
        dict(id=str(api["agents"]["mine"]), name="mine", kinds=["http", "tcp"]),
        # An agent from before version 10 never says. The revoked one is not a place.
        dict(id=str(never), name="older", kinds=None),
    ]
    assert (await api["call"]("GET", "/places", who=api["other"])).status_code in (403, 404)
    key = await api["key"]("alerts:read")
    assert (await api["call"]("GET", "/places", who=key)).status_code == 403


async def test_an_alert_does_not_outlive_what_the_check_watched(api):
    """Nothing judges a check that is deleted, turned off or moved, so its open alert is closed."""
    # Read without loading: the fixture's session has since committed and rolled back.
    device = sa_inspect(api["device"]).identity[0]

    async def firing(check):
        await api["db"].execute(
            text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,message)
                VALUES(:d,:t,'firing','warning',:m,'fixture')"""),
            dict(d=device, t=api["owner"]["tenant_id"], m=f"check:{check}"),
        )
        await api["db"].commit()

    async def still_open(check):
        n = await api["db"].scalar(
            text("""SELECT count(*) FROM alert_events
                WHERE metric=:m AND status='firing' AND resolved_at IS NULL"""),
            dict(m=f"check:{check}"),
        )
        await api["db"].rollback()
        return n

    named = PING | dict(device_id=str(device))
    for change in ("rename", "disable", "move", "delete"):
        check = (await api["make"](name=change, device_id=str(device))).json()["id"]
        await firing(check)
        body = named | dict(name=change)
        if change == "rename":
            assert (await api['call']("PUT", f"/{check}", json=body | dict(name="new"))).status_code == 200  # fmt: skip
            assert await still_open(check) == 1
            continue
        if change == "disable":
            sent = await api["call"]("PUT", f"/{check}", json=body | dict(enabled=False))
        elif change == "move":
            sent = await api["call"]("PUT", f"/{check}", json=body | dict(device_id=None))
        else:
            sent = await api["call"]("DELETE", f"/{check}")
        assert sent.status_code in (200, 204), sent.text
        assert await still_open(check) == 0, change
