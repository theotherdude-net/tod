"""The inputs of `correlate` read from the real tables as the service role.

Two organizations hold the same names and addresses. The superuser session only prepares rows.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.correlation import correlate
from app.services.correlation_inputs import MOST, POLLER, load

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
NAMES = ("root", "c1", "c2", "sw")


def at(minutes):
    return NOW + timedelta(minutes=minutes)


EVENT = text("""INSERT INTO telemetry_events
    (received_at,id,tenant_id,device_id,source,match,binding_id,binding_revision,message,
     attributes,source_address,collector)
    VALUES(:at,:id,:t,:d,:source,'bound',gen_random_uuid(),1,:message,CAST(:attributes AS jsonb),
     '192.0.2.21','main')""")


@pytest_asyncio.fixture
async def world(admin_session, service_engine, create_test_tenant, create_test_device):
    db = admin_session
    w = dict(db=db, instance=f"fixture-{uuid.uuid4().hex}")
    for who in "ab":
        tenant = await create_test_tenant(db)
        org = dict(tenant=tenant.id, alerts={}, events={})
        for n, name in enumerate(NAMES):
            made = await create_test_device(db, tenant.id, hostname=name, ip_address=f"192.0.2.{n + 1}")  # fmt: skip
            org[name] = made.id
        await db.execute(
            text("UPDATE devices SET upstream_id=:up WHERE tenant_id=:t AND id=ANY(:ids)"),
            dict(up=org["root"], t=tenant.id, ids=[org["c1"], org["c2"]]),
        )
        await db.execute(
            text("""UPDATE devices SET status='offline', last_seen=:seen, polling_profile='balanced'
                WHERE tenant_id=:t AND id<>:sw"""),
            dict(seen=at(-9), t=tenant.id, sw=org["sw"]),
        )
        await db.execute(
            text("UPDATE devices SET status='online', last_seen=:seen WHERE id=:sw"),
            dict(seen=at(-1), sw=org["sw"]),
        )
        org["agent"] = await db.scalar(
            text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,digest,last_seen)
                VALUES(:t,'agent',120,:digest,:seen) RETURNING id"""),
            dict(t=tenant.id, digest=uuid.uuid4().hex * 2, seen=at(-2)),
        )
        org["check"] = await db.scalar(
            text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents,device_id,
                    failing_after,min_vantages)
                VALUES(:t,'gateway','ping','192.0.2.1',true,:agents,:d,2,1) RETURNING id"""),
            dict(t=tenant.id, agents=[org["agent"]], d=org["root"]),
        )
        w[who] = org
    await db.commit()

    async def fire(who, key, device, minutes, metric="offline", resolved=None):
        org = w[who]
        org["alerts"][key] = await db.scalar(
            text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,fired_at,
                    resolved_at) VALUES(:d,:t,:s,'critical',:m,:f,:r) RETURNING id"""),
            dict(d=org[device], t=org["tenant"], m=metric, f=at(minutes),
                 r=None if resolved is None else at(resolved),
                 s="firing" if resolved is None else "resolved"),
        )  # fmt: skip

    async def result(who, state, minutes, place=None):
        org = w[who]
        await db.execute(
            text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state)
                VALUES(:at,:t,:c,:v,:s)"""),
            dict(at=at(minutes), t=org["tenant"], c=org["check"], v=place, s=state),
        )

    async def event(who, key, device, minutes, source, message, **attributes):
        org = w[who]
        org["events"][key] = uuid.uuid4()
        await db.execute(
            EVENT,
            dict(at=at(minutes), id=org["events"][key], t=org["tenant"], d=org[device],
                 source=source, message=message, attributes=json.dumps(attributes)),
        )  # fmt: skip

    as_service = async_sessionmaker(service_engine, class_=AsyncSession, expire_on_commit=False)

    async def read(who, **more):
        await db.commit()
        async with as_service() as session:
            assert await session.scalar(text("SELECT current_user")) == "tod_service"
            return await load(session, w[who]["tenant"], NOW, **more)

    async def window(who, start, end, devices=("root",), suppress=True):
        org = w[who]
        await db.execute(
            text("""INSERT INTO maintenance_windows(tenant_id,name,device_ids,start_at,end_at,
                    suppress_alerts) VALUES(:t,'planned work',CAST(:d AS jsonb),:s,:e,:on)"""),
            dict(t=org["tenant"], d=json.dumps([str(org[k]) for k in devices]),
                 s=at(start), e=at(end), on=suppress),
        )  # fmt: skip

    async def reading(who, device, minutes, state="OK", provider="agent", subject="snmp"):
        org = w[who]
        await db.execute(
            text("""INSERT INTO integration_observations
                (tenant_id,provider,integration_id,site_id,subject,observed_at,payload)
                VALUES(:t,:p,:a,:site,:subject,:at,CAST(:payload AS jsonb))"""),
            dict(t=org["tenant"], p=provider, a=org["agent"], site=uuid.UUID(int=7),
                 subject=f"{subject}:{org[device]}", at=at(minutes),
                 payload=json.dumps(dict(state=state, ticks=1, linked_device=str(org[device])))),
        )  # fmt: skip

    w.update(fire=fire, result=result, event=event, read=read, window=window, reading=reading)
    w["as_service"] = as_service
    try:
        yield w
    finally:
        await db.rollback()
        tenants = [w["a"]["tenant"], w["b"]["tenant"]]
        for table in ("telemetry_events", "check_results"):
            await db.execute(text(f"DELETE FROM {table} WHERE tenant_id=ANY(:t)"), dict(t=tenants))
        await db.execute(
            text("DELETE FROM poller_heartbeats WHERE instance=:i"), dict(i=w["instance"])
        )
        await db.execute(
            text("DELETE FROM ingest_gaps WHERE poller_instance=:i"), dict(i=w["instance"])
        )
        await db.commit()


async def outage(w):
    """The same failure in both organizations, with one more alert and event in the first."""
    for who in "ab":
        await w["fire"](who, "root", "root", -8)
        await w["fire"](who, "c1", "c1", -7)
        await w["fire"](who, "c2", "c2", -7)
        await w["fire"](who, "old", "sw", -60, resolved=-50)
        await w["result"](who, "fail", -3)
        await w["result"](who, "fail", -2)
        await w["result"](who, "ok", -2, w[who]["agent"])
        await w["event"](who, "log", "sw", -8, "syslog", "ether5 link down")
    await w["fire"]("a", "check", "root", -6, f"check:{w['a']['check']}")
    await w["event"]("a", "trap", "sw", -7, "trap", "linkDown",
                     trap_oid="1.3.6.1.6.3.1.1.5.3", if_name="ether7")  # fmt: skip
    await w["event"]("a", "noise", "sw", -7, "syslog", "user admin logged in")
    await w["event"]("a", "early", "sw", -8 - 16, "syslog", "ether9 link down")


def ids(found):
    """Every id of any kind that an answer holds."""
    seen = set()
    for a in found["alerts"]:
        seen |= {a["id"], a["device_id"]}
    for row in found["links"]:
        seen |= {row["a_device"], row["b_device"]}
    seen |= {h["device_id"] for h in found["health"]}
    for c in found["checks"]:
        seen |= {c["id"], c["device_id"]} | {p for p in c["by_vantage"] if p != "server"}
    for e in found["events"]:
        seen |= {e["id"], e["device_id"]}
    for v in found["vantages"]:
        seen |= set(v["devices"]) | ({uuid.UUID(v["id"])} if v["id"] != POLLER else set())
    return seen


def own(org):
    return (
        {org[name] for name in NAMES}
        | {org["agent"], org["check"]}
        | set(org["alerts"].values())
        | set(org["events"].values())
    )


async def test_each_organization_reads_only_its_own_rows(world):
    await outage(world)
    ours, theirs = await world["read"]("a"), await world["read"]("b")
    a, b = world["a"], world["b"]
    assert ids(ours) <= own(a) and not ids(ours) & own(b)
    assert ids(theirs) <= own(b) and not ids(theirs) & own(a)
    assert {x["id"] for x in ours["alerts"]} == {a["alerts"][k] for k in ("root", "c1", "c2", "check")}  # fmt: skip
    assert {x["id"] for x in theirs["alerts"]} == {b["alerts"][k] for k in ("root", "c1", "c2")}
    assert len(ours["events"]) == 2 and len(theirs["events"]) == 1
    assert ours["cut"] == theirs["cut"] == []


async def test_the_rows_read_are_the_ones_correlate_needs(world):
    await outage(world)
    a = world["a"]
    found = await world["read"]("a")
    assert sorted((str(x["a_device"]), str(x["b_device"])) for x in found["links"]) == sorted(
        (str(a[c]), str(a["root"])) for c in ("c1", "c2")
    )
    assert {x["confidence"] for x in found["links"]} == {"declared"}
    health = {h["device_id"]: h for h in found["health"]}
    assert health[a["root"]] == dict(device_id=a["root"], at=at(-9), up=False, interval_s=20)
    assert health[a["sw"]] == dict(device_id=a["sw"], at=at(-1), up=True, interval_s=None)
    (check,) = found["checks"]
    assert (check["id"], check["device_id"], check["state"]) == (a["check"], a["root"], "failing")
    assert (check["failing"], check["passing"]) == (["server"], [a["agent"]])
    assert sorted((e["port"], e["kind"], e["at"]) for e in found["events"]) == [
        ("ether5", "link_down", at(-8)),
        ("ether7", "link_down", at(-7)),
    ]
    assert {e["device_id"] for e in found["events"]} == {a["sw"]}
    agent, poller = found["vantages"]
    assert agent == dict(id=str(a["agent"]), devices=[a["root"]], heartbeat_at=at(-2), gaps=[],
                         max_silence_s=360, samples_recorded=False)  # fmt: skip
    assert (poller["id"], set(poller["devices"])) == (POLLER, {a["root"], a["c1"], a["c2"]})


async def held(world, who):
    found = await world["read"](who)
    keys = {id: key for key, id in world[who]["alerts"].items()}
    return {keys[a["id"]]: a["held_until"] for a in found["alerts"]}


async def test_maintenance_marks_only_its_own_organizations_alerts_until_the_window_ends(world):
    await outage(world)
    await world["window"]("a", -30, 60)
    await world["window"]("a", -30, 45)
    await world["window"]("a", -30, 90, devices=("c1",), suppress=False)
    await world["window"]("a", -30, -5, devices=("c2",))
    await world["window"]("a", 1, 90, devices=("c2",))
    assert await held(world, "a") == dict(root=at(60), check=at(60), c1=None, c2=None)
    assert await held(world, "b") == dict(root=None, c1=None, c2=None)
    await world["window"]("b", -30, 20, devices=())
    assert await held(world, "b") == dict(root=at(20), c1=at(20), c2=at(20))
    assert (await held(world, "a"))["c1"] is None


async def test_identity_alert_is_never_held_as_the_product_never_holds_it(world):
    await world["fire"]("a", "cert", "root", -5, "certificate_changed")
    await world["fire"]("a", "down", "root", -5)
    await world["window"]("a", -30, 60)
    assert await held(world, "a") == dict(cert=None, down=at(60))


async def test_each_agent_watches_what_its_own_organizations_stored_readings_show(world):
    await outage(world)
    a, b = world["a"], world["b"]
    await world["reading"]("a", "sw", -1)
    await world["reading"]("a", "c1", -3)
    await world["reading"]("a", "c1", -1, "UNKNOWN")
    await world["reading"]("a", "c2", -60)
    await world["reading"]("a", "root", -1, provider="unifi")
    await world["reading"]("a", "root", -1, subject="check")
    await world["reading"]("b", "root", -2)
    found = await world["read"]("a")
    agent = found["vantages"][0]
    assert agent["id"] == str(a["agent"])
    assert (agent["watches"], agent["samples_recorded"]) == (
        sorted([a["sw"], a["c1"]], key=str),
        True,
    )
    assert dict(device_id=a["sw"], at=at(-1), up=True, interval_s=120) in found["health"]
    assert dict(device_id=a["c1"], at=at(-1), up=False, interval_s=120) in found["health"]
    sampled = [h for h in found["health"] if h["interval_s"] == 120]
    assert {(h["device_id"], h["at"]) for h in sampled} == {(a["sw"], at(-1)), (a["c1"], at(-1))}
    other = (await world["read"]("b"))["vantages"][0]
    assert (other["id"], other["watches"]) == (str(b["agent"]), [b["root"]])


async def test_agent_with_no_stored_reading_says_its_samples_are_not_recorded(world):
    await outage(world)
    await world["reading"]("b", "root", -2)
    agent = (await world["read"]("a"))["vantages"][0]
    assert agent["samples_recorded"] is False and "watches" not in agent


async def test_the_poller_watches_only_devices_it_polls(world):
    await outage(world)
    a = world["a"]
    assert (await world["read"]("a"))["vantages"][-1]["watches"] == []
    db = world["db"]
    await db.execute(
        text("UPDATE devices SET encrypted_credentials=:c WHERE id=ANY(:ids)"),
        dict(c=b"not a credential", ids=[a["sw"], a["c1"], a["c2"]]),
    )
    await db.execute(text("UPDATE devices SET last_seen=NULL WHERE id=:d"), dict(d=a["c2"]))
    poller = (await world["read"]("a"))["vantages"][-1]
    assert poller["watches"] == sorted([a["sw"], a["c1"]], key=str)


async def test_the_answer_goes_straight_into_correlate(world):
    await outage(world)
    # A poller that reports: with no heartbeat at all it would itself be the answer.
    await world["db"].execute(
        text("INSERT INTO poller_heartbeats(instance,last_seen_at,started_at) VALUES(:i,:s,:s)"),
        dict(i=world["instance"], s=at(-0.5)),
    )
    found = await world["read"]("b")
    b = world["b"]
    assert found.pop("cut") == []
    (group,) = correlate(NOW, **found)
    assert (group["kind"], group["root"], group["level"]) == ("device", b["root"], "possible")
    assert group["members"] == [b["alerts"][k] for k in ("root", *sorted(("c1", "c2"), key=lambda k: str(b["alerts"][k])))]  # fmt: skip
    assert [e["kind"] for e in group["evidence_for"]] == ["offline", "check_failing"]
    assert [(e["kind"], e["place"]) for e in group["evidence_against"]] == [
        ("check_passing", str(b["agent"]))
    ]


async def test_poller_heartbeat_and_outages_are_read_for_the_installation(world):
    await outage(world)
    db = world["db"]
    await db.execute(
        text("INSERT INTO poller_heartbeats(instance,last_seen_at,started_at) VALUES(:i,:s,:s)"),
        dict(i=world["instance"], s=at(-4)),
    )
    for start, stop in ((-9, -8.5), (-600, -590), (-3000, -2990)):
        await db.execute(
            text("""INSERT INTO ingest_gaps(kind,started_at,ended_at,reason,poller_instance)
                VALUES('poller_outage',:a,:b,'poller was not running',:i)"""),
            dict(a=at(start), b=at(stop), i=world["instance"]),
        )
    await db.execute(
        text("""INSERT INTO ingest_gaps(kind,tenant_id,device_id,stream,started_at,reason,
                poller_instance) VALUES('publish_failure',:t,:d,'metrics',:a,'bus',:i)"""),
        dict(t=world["a"]["tenant"], d=world["a"]["root"], a=at(-9), i=world["instance"]),
    )
    for who in "ab":
        poller = (await world["read"](who))["vantages"][-1]
        assert poller["id"] == POLLER
        assert poller["heartbeat_at"] >= at(-4)
        assert dict(start=at(-9), stop=at(-8.5)) in poller["gaps"]
        assert not [g for g in poller["gaps"] if g["start"] in (at(-600), at(-3000))]


async def test_an_organizations_own_gap_rows_are_never_read_only_the_installations(world):
    await outage(world)
    db = world["db"]
    gap = text("""INSERT INTO ingest_gaps(kind,tenant_id,device_id,stream,started_at,ended_at,
            reason,poller_instance) VALUES(:k,:t,:d,:s,:a,:b,'test',:i)""")
    for n, who in enumerate("ab"):
        org = world[who]
        for kind in ("poller_outage", "publish_failure"):
            await db.execute(
                gap,
                dict(k=kind, t=org["tenant"], d=org["root"], s="metrics", a=at(-7 + n),
                     b=at(-6.5 + n), i=world["instance"]),
            )  # fmt: skip
    for kind, start in (("poller_outage", -9), ("publish_failure", -5)):
        await db.execute(
            gap,
            dict(k=kind, t=None, d=None, s=None, a=at(start), b=at(start + 0.5),
                 i=world["instance"]),
        )  # fmt: skip
    for who in "ab":
        gaps = (await world["read"](who))["vantages"][-1]["gaps"]
        assert dict(start=at(-9), stop=at(-8.5)) in gaps
        assert not [g for g in gaps if g["start"] in (at(-7), at(-6), at(-5))]


@pytest.mark.parametrize(
    "columns", ["*", "id", "device_id", "stream", "reason", "poller_instance", "dropped_samples"]
)
async def test_the_service_role_reads_four_columns_of_the_gap_table_and_no_other(world, columns):
    await world["db"].commit()
    async with world["as_service"]() as session:
        assert await session.scalar(text("SELECT current_user")) == "tod_service"
        await session.execute(
            text("SELECT tenant_id, kind, started_at, ended_at FROM ingest_gaps LIMIT 1")
        )
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text(f"SELECT {columns} FROM ingest_gaps LIMIT 1"))


async def test_organization_with_no_firing_alert_gets_empty_inputs(world):
    await world["fire"]("a", "old", "sw", -60, resolved=-50)
    await world["fire"]("b", "root", "root", -8)
    found = await world["read"]("a")
    assert [found[k] for k in ("alerts", "links", "health", "checks", "events", "cut")] == [[]] * 6
    assert correlate(NOW, **{k: v for k, v in found.items() if k != "cut"}) == []


async def test_alert_fired_after_the_given_time_is_not_read(world):
    await world["fire"]("a", "later", "root", 0.5)
    assert (await world["read"]("a"))["alerts"] == []


async def test_reaching_a_limit_reads_the_newest_rows_and_says_so(world):
    await outage(world)
    a = world["a"]
    found = await world["read"]("a", most=MOST | dict(alerts=2, devices=3, events=1, results=1))
    assert found["cut"] == ["alerts", "devices", "results", "events"]
    assert {x["id"] for x in found["alerts"]} == {a["alerts"]["check"], *(
        sorted((a["alerts"]["c1"], a["alerts"]["c2"]), key=str)[:1]
    )}  # fmt: skip
    assert [e["port"] for e in found["events"]] == ["ether7"]
    assert len(found["health"]) == 3


async def test_row_level_security_is_a_second_wall_for_a_signed_in_login(
    world, app_session_factory
):
    await outage(world)
    await world["db"].commit()
    async with app_session_factory(str(world["b"]["tenant"])) as session:
        assert await session.scalar(text("SELECT current_user")) == "app_user"
        found = await load(session, world["a"]["tenant"], NOW)
        assert found["alerts"] == [] and found["health"] == []


async def test_the_loader_is_for_the_service_role_a_signed_in_login_cannot_read_agents(
    world, app_session_factory
):
    await outage(world)
    await world["db"].commit()
    async with app_session_factory(str(world["a"]["tenant"])) as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await load(session, world["a"]["tenant"], NOW)
