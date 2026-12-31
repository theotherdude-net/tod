"""Alerts are grouped into incidents by a sweep that no alert writer knows about.

The sweep runs as the service login. What a person can read is read as `app_user` inside
their organization. A superuser passes every grant and policy, so it only prepares rows.
Two organizations with the same devices and alerts exist in every test.
"""

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import alert_evaluator, incidents, maintenance, maintenance_delivery

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
REAL_DISPATCH = alert_evaluator._dispatch_async
TABLES = ("incidents", "incident_alerts", "incident_actions")
# The API names the signed-in person for the transaction, as it names their organization.
ME = "SELECT set_config('app.current_user', :me, true)"


@pytest_asyncio.fixture
async def world(admin_session, service_engine, app_session_factory, create_test_tenant, create_test_device, monkeypatch):  # fmt: skip
    db = admin_session
    as_service = async_sessionmaker(service_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(incidents, "AdminAsyncSessionLocal", as_service)
    now = datetime.now(UTC).replace(microsecond=0)
    w = dict(db=db, now=now, as_service=as_service)
    for who in "ab":
        tenant = await create_test_tenant(db)
        # The same names and addresses in both: nothing may be matched by either.
        router = await create_test_device(db, tenant.id, hostname="router", ip_address="192.0.2.1")
        switch = await create_test_device(db, tenant.id, hostname="switch", ip_address="192.0.2.2")
        w[who] = dict(tenant=tenant.id, router=router.id, switch=switch.id)
    await db.commit()

    async def fire(who, device, metric, minutes=0.0):
        """An alert as any writer leaves it: one firing row."""
        alert = await db.scalar(
            text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,message,fired_at)
                VALUES(:d,:t,'firing','critical',:m,:message,:at) RETURNING id"""),
            dict(d=w[who][device], t=w[who]["tenant"], m=metric, message=f"{device} {metric}",
                 at=now + timedelta(minutes=minutes)),
        )  # fmt: skip
        await db.commit()
        return alert

    async def resolve(alert, minutes):
        await db.execute(
            text("UPDATE alert_events SET status='resolved',resolved_at=:at WHERE id=:id"),
            dict(id=alert, at=now + timedelta(minutes=minutes)),
        )
        await db.commit()

    async def recovery_record(who, device, metric, minutes):
        """The second row the rule evaluator writes when an alert clears. It never fired."""
        at = now + timedelta(minutes=minutes)
        await db.execute(
            text("""INSERT INTO alert_events
                    (device_id,tenant_id,status,severity,metric,message,fired_at,resolved_at)
                VALUES(:d,:t,'resolved','critical',:m,'Resolved',:at,:at)"""),
            dict(d=w[who][device], t=w[who]["tenant"], m=metric, at=at),
        )
        await db.commit()

    async def window(who, device, name="planned"):
        await db.execute(
            text("""INSERT INTO maintenance_windows(tenant_id,name,device_ids,start_at,end_at)
                VALUES(:t,:name,jsonb_build_array(CAST(:d AS text)),
                       now() - interval '1 hour',now() + interval '1 hour')"""),
            dict(t=w[who]["tenant"], d=str(w[who][device]), name=name),
        )
        await db.commit()

    async def end_window(who, name="planned"):
        await db.execute(
            text("""UPDATE maintenance_windows SET end_at=now() - interval '1 second'
                WHERE tenant_id=:t AND name=:name"""),
            dict(t=w[who]["tenant"], name=name),
        )
        await db.commit()

    async def sweep(minutes=0.0):
        return await incidents.sweep(now + timedelta(minutes=minutes))

    async def seen(who):
        """The organization's incidents as one of its people reads them, oldest first."""
        async with app_session_factory(str(w[who]["tenant"])) as person:
            assert await person.scalar(text("SELECT current_user")) == "app_user"
            found = await person.execute(
                text("""SELECT i.id,i.state,i.title,
                        (SELECT coalesce(jsonb_object_agg(CAST(l.alert_id AS text),l.role || ' ' || l.reason),'{}')
                         FROM incident_alerts l WHERE l.incident_id=i.id)
                    FROM incidents i ORDER BY i.opened_at,i.title""")
            )
            return [
                dict(id=id, state=state, title=title,
                     alerts={uuid.UUID(k): v for k, v in alerts.items()})
                for id, state, title, alerts in found
            ]  # fmt: skip

    w.update(fire=fire, resolve=resolve, recovery_record=recovery_record, window=window,
             end_window=end_window, sweep=sweep, seen=seen)  # fmt: skip
    yield w
    await db.rollback()
    for who in "ab":
        await db.execute(text("DELETE FROM tenants WHERE id=:id"), dict(id=w[who]["tenant"]))
    await db.commit()


async def test_the_first_alert_opens_an_incident_and_the_device_s_next_alert_joins_it(world):
    w = world
    down = await w["fire"]("a", "router", "offline")
    assert await w["sweep"]() == 1
    (incident,) = await w["seen"]("a")
    assert (incident["state"], incident["title"]) == ("open", "router offline")
    assert incident["alerts"] == {down: "trigger first"}
    busy = await w["fire"]("a", "router", "cpu_load", 1)
    other = await w["fire"]("a", "switch", "offline", 1)
    assert await w["sweep"](1) == 2
    first, second = await w["seen"]("a")
    assert first["id"] == incident["id"]
    assert first["alerts"] == {down: "trigger first", busy: "related same_device"}
    assert (second["state"], second["alerts"]) == ("open", {other: "trigger first"})
    # Nothing is left to do, and the other organization got nothing.
    assert await w["sweep"](1) == 0
    assert len(await w["seen"]("a")) == 2
    assert await w["seen"]("b") == []


async def test_an_alert_that_fires_again_in_the_quiet_period_reopens_its_incident(world):
    w = world
    down = await w["fire"]("a", "router", "offline")
    await w["sweep"]()
    await w["resolve"](down, 1)
    await w["recovery_record"]("a", "router", "offline", 1)
    assert await w["sweep"](1) == 0
    (incident,) = await w["seen"]("a")
    assert (incident["state"], incident["alerts"]) == ("recovered", {down: "trigger first"})
    again = await w["fire"]("a", "router", "offline", 10)
    assert await w["sweep"](10) == 1
    (incident,) = await w["seen"]("a")
    assert incident["state"] == "open"
    assert incident["alerts"] == {down: "trigger first", again: "related recurred"}
    # Quiet is counted from the last recovery: 14 minutes is not enough, 15 is.
    await w["resolve"](again, 11)
    await w["sweep"](11)
    await w["sweep"](25)
    assert [i["state"] for i in await w["seen"]("a")] == ["recovered"]
    await w["sweep"](26)
    assert [i["state"] for i in await w["seen"]("a")] == ["closed"]
    closed_at = await w["db"].scalar(
        text("SELECT closed_at FROM incidents WHERE id=:id"), dict(id=incident["id"])
    )
    await w["db"].rollback()
    assert closed_at == w["now"] + timedelta(minutes=26)
    # A closed incident stays closed. The same alert now starts a new one.
    later = await w["fire"]("a", "router", "offline", 27)
    assert await w["sweep"](27) == 1
    old, new = await w["seen"]("a")
    assert (old["state"], new["state"]) == ("closed", "open")
    assert new["alerts"] == {later: "trigger first"}
    assert await w["seen"]("b") == []


async def test_a_sweep_that_comes_late_does_not_reopen_an_incident_past_its_quiet_period(world):
    w = world
    down = await w["fire"]("a", "router", "offline")
    await w["sweep"]()
    await w["resolve"](down, 1)
    await w["sweep"](1)
    # No sweep ran between the 1st and the 17th minute.
    again = await w["fire"]("a", "router", "offline", 17)
    assert await w["sweep"](17) == 1
    old, new = await w["seen"]("a")
    assert (old["state"], old["alerts"]) == ("closed", {down: "trigger first"})
    assert (new["state"], new["alerts"]) == ("open", {again: "trigger first"})
    assert await w["seen"]("b") == []


async def test_an_alert_that_cleared_before_any_sweep_saw_it_still_gets_its_record(world):
    w = world
    blip = await w["fire"]("a", "router", "offline")
    await w["resolve"](blip, 0.1)
    assert await w["sweep"](0.2) == 1
    (incident,) = await w["seen"]("a")
    assert (incident["state"], incident["alerts"]) == ("recovered", {blip: "trigger first"})
    assert await w["seen"]("b") == []


async def test_an_alert_raised_in_maintenance_attaches_without_an_open_incident(world):
    w = world
    await w["window"]("a", "router")
    held = await w["fire"]("a", "router", "offline")
    unplanned = await w["fire"]("a", "switch", "offline")
    assert await w["db"].scalar(
        text("SELECT maintenance_end IS NOT NULL FROM alert_events WHERE id=:id"), dict(id=held)
    )
    await w["db"].rollback()
    assert await w["sweep"]() == 2
    by_title = {i["title"]: i for i in await w["seen"]("a")}
    assert by_title["router offline"]["alerts"] == {held: "trigger first"}
    assert by_title["router offline"]["state"] == "recovered"
    assert by_title["switch offline"]["state"] == "open"
    # It is not closed while its alert is still firing, however long the window lasts.
    await w["sweep"](20)
    assert {i["title"]: i["state"] for i in await w["seen"]("a")} == {
        "router offline": "recovered",
        "switch offline": "open",
    }
    # An alert raised in maintenance on a device that already has an open incident joins it.
    await w["window"]("a", "switch", "second")
    also = await w["fire"]("a", "switch", "cpu_load", 20)
    assert await w["sweep"](20) == 1
    by_title = {i["title"]: i for i in await w["seen"]("a")}
    assert by_title["switch offline"]["alerts"] == {
        unplanned: "trigger first",
        also: "related same_device",
    }
    assert by_title["switch offline"]["state"] == "open"
    # The window ends and the router is still down: now it is an open incident.
    await w["end_window"]("a")
    assert await w["sweep"](21) == 0
    by_title = {i["title"]: i for i in await w["seen"]("a")}
    assert by_title["router offline"]["state"] == "open"
    assert len(by_title) == 2
    assert await w["seen"]("b") == []


async def test_sweeps_running_at_once_create_one_incident_for_each_event(world):
    w = world
    alerts = {
        await w["fire"]("a", "router", "offline"),
        await w["fire"]("a", "router", "cpu_load", 0.1),
        await w["fire"]("a", "switch", "offline"),
        await w["fire"]("b", "router", "offline"),
    }
    attached = await asyncio.gather(*(incidents.sweep(w["now"]) for _ in range(4)))
    assert sum(attached) == 4
    mine, theirs = await w["seen"]("a"), await w["seen"]("b")
    assert [len(i["alerts"]) for i in mine] == [2, 1]
    assert [len(i["alerts"]) for i in theirs] == [1]
    assert {a for i in mine + theirs for a in i["alerts"]} == alerts
    # The schema is the last word: one alert is in one incident.
    async with w["as_service"]() as service:
        with pytest.raises(DBAPIError, match="incident_alerts_pkey"):
            await service.execute(
                text("""INSERT INTO incident_alerts(tenant_id,incident_id,alert_id,role,reason)
                    VALUES(:t,:i,:a,'related','again')"""),
                dict(t=w["a"]["tenant"], i=mine[1]["id"], a=next(iter(mine[0]["alerts"]))),
            )


async def test_an_organization_never_sees_or_joins_another_s_incidents(world, app_session_factory):
    w = world
    for who in "ab":
        await w["fire"](who, "router", "offline")
    assert await w["sweep"]() == 2
    (mine,), (theirs,) = await w["seen"]("a"), await w["seen"]("b")
    assert mine["id"] != theirs["id"] and not set(mine["alerts"]) & set(theirs["alerts"])
    # The same device and metric in the other organization: its own incident, never the first's.
    second = await w["fire"]("b", "router", "cpu_load", 1)
    assert await w["sweep"](1) == 1
    assert (await w["seen"]("a")) == [mine]
    assert second in (await w["seen"]("b"))[0]["alerts"]
    a, b = w["a"]["tenant"], w["b"]["tenant"]
    actor = uuid.uuid4()
    act = """INSERT INTO incident_actions(tenant_id,incident_id,actor_id,action)
        VALUES(:t,:i,:actor,'acknowledge')"""
    async with app_session_factory(str(a)) as person:
        await person.execute(text(ME), dict(me=str(actor)))
        await person.execute(text(act), dict(t=a, i=mine["id"], actor=actor))
        for table in TABLES:
            counts = await person.execute(
                text(f"""SELECT count(*) FILTER (WHERE tenant_id=:a),
                    count(*) FILTER (WHERE tenant_id<>:a) FROM {table}"""),
                dict(a=a),
            )
            own, other = counts.one()
            assert own >= 1 and other == 0, table
        # Neither under the other organization's name, nor under their own on its incident.
        for tenant, refusal in ((b, "row-level security"), (a, "foreign key")):
            point = await person.begin_nested()
            with pytest.raises(DBAPIError, match=refusal):
                await person.execute(text(act), dict(t=tenant, i=theirs["id"], actor=actor))
            await point.rollback()
    # Someone who chose no organization reads nothing.
    async with app_session_factory() as nobody:
        for table in TABLES:
            assert await nobody.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
    # The service reaches both, and still cannot put one organization's alert in the other's incident.
    async with w["as_service"]() as service:
        assert await service.scalar(text("SELECT count(DISTINCT tenant_id) FROM incidents")) == 2
        third = await w["fire"]("b", "switch", "offline", 2)
        with pytest.raises(DBAPIError, match="foreign key"):
            await service.execute(
                text("""INSERT INTO incident_alerts(tenant_id,incident_id,alert_id,role,reason)
                    VALUES(:t,:i,:alert,'related','crossed')"""),
                dict(t=b, i=mine["id"], alert=third),
            )


async def test_an_alert_never_reaches_an_incident_of_another_organization(world):
    """Whatever the two have in common, and whichever statement the service runs."""
    w, db = world, world["db"]
    a, b = w["a"], w["b"]
    await w["fire"]("a", "router", "offline")
    await w["sweep"]()
    (mine,) = await w["seen"]("a")
    # An alert of the second organization that names the first's device, as a device that
    # changed hands would leave behind. The first has an open incident on that very device.
    crossed = await db.scalar(
        text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,message,fired_at)
            VALUES(:d,:t,'firing','critical','offline','crossed',:at) RETURNING id"""),
        dict(d=a["router"], t=b["tenant"], at=w["now"] + timedelta(minutes=1)),
    )
    await db.commit()
    own = await w["fire"]("b", "router", "offline", 1)
    assert await w["sweep"](1) == 2
    assert await w["seen"]("a") == [mine]
    theirs = await w["seen"]("b")
    assert sorted(list(i["alerts"].items()) for i in theirs) == sorted(
        [[(crossed, "trigger first")], [(own, "trigger first")]]
    )
    roots = await db.execute(
        text("SELECT title,root_device_id FROM incidents WHERE tenant_id=:t"), dict(t=b["tenant"])
    )
    assert dict(roots.all()) == {"crossed": None, "router offline": b["router"]}
    # The same signature on every incident joins nothing either.
    await db.execute(text("UPDATE incidents SET signature='{offline,router,192.0.2.1}'"))
    await db.commit()
    more = await w["fire"]("b", "router", "cpu_load", 2)
    again = await db.scalar(
        text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,message,fired_at)
            VALUES(:d,:t,'firing','critical','cpu_load','crossed again',:at) RETURNING id"""),
        dict(d=a["router"], t=b["tenant"], at=w["now"] + timedelta(minutes=2)),
    )
    await db.commit()
    assert await w["sweep"](2) == 2
    assert await w["seen"]("a") == [mine]
    joined = {alert: i["title"] for i in await w["seen"]("b") for alert in i["alerts"]}
    assert joined == {crossed: "crossed", again: "crossed", own: "router offline",
                      more: "router offline"}  # fmt: skip
    # Statements the sweep never runs are refused by the table itself, under either name.
    loose = await w["fire"]("b", "switch", "offline", 3)
    attach = """INSERT INTO incident_alerts(tenant_id,incident_id,alert_id,role,reason)
        VALUES(:t,:i,:alert,'related','crossed')"""
    async with w["as_service"]() as service:
        conn = await service.connection()
        assert await conn.scalar(text("SELECT current_user")) == "tod_service"
        for tenant, refusal in (
            (a["tenant"], "another organization"),
            (b["tenant"], "foreign key"),
        ):
            said = await _ran(conn, attach, dict(t=tenant, i=mine["id"], alert=loose))
            assert said and refusal in said, (refusal, said)
        # Nor can an attachment be moved afterwards.
        said = await _ran(conn, "UPDATE incident_alerts SET tenant_id=:t", dict(t=a["tenant"]))
        assert said and "permission denied for" in said, said
    assert await w["seen"]("a") == [mine]


async def test_incidents_go_when_their_organization_goes(world):
    w = world
    for who in "ab":
        await w["fire"](who, "router", "offline")
    await w["sweep"]()
    (mine,) = await w["seen"]("a")
    await w["db"].execute(
        text("""INSERT INTO incident_actions(tenant_id,incident_id,actor_id,action)
            VALUES(:t,:i,:actor,'close')"""),
        dict(t=w["a"]["tenant"], i=mine["id"], actor=uuid.uuid4()),
    )
    await w["db"].execute(text("DELETE FROM tenants WHERE id=:t"), dict(t=w["a"]["tenant"]))
    await w["db"].commit()
    for table in TABLES:
        left = await w["db"].scalar(
            text(f"SELECT count(*) FROM {table} WHERE tenant_id=:t"), dict(t=w["a"]["tenant"])
        )
        assert left == 0, table
    await w["db"].rollback()
    assert len(await w["seen"]("b")) == 1


# Letters: r SELECT, a INSERT, w UPDATE, d DELETE.
GRANTED = {
    "incidents": dict(app_user="r", tod_service="raw", poller_user=""),
    "incident_alerts": dict(app_user="r", tod_service="ra", poller_user=""),
    "incident_actions": dict(app_user="ra", tod_service="a", poller_user=""),
}
STATEMENTS = dict(
    r="SELECT 1 FROM {t} LIMIT 0",
    a="INSERT INTO {t} SELECT * FROM {t} WHERE false",
    w="UPDATE {t} SET tenant_id=tenant_id WHERE false",
    d="DELETE FROM {t} WHERE false",
)
PRIVILEGES = dict(r="SELECT", a="INSERT", w="UPDATE", d="DELETE")


async def _ran(conn, statement, params=None):
    """Run one statement in a savepoint. Return the refusal, or None when it ran."""
    point = await conn.begin_nested()
    try:
        await conn.execute(text(statement), params or {})
    except DBAPIError as e:
        await point.rollback()
        return str(e.orig)
    await point.rollback()
    return None


async def test_each_login_can_do_to_incidents_exactly_what_it_was_granted(
    admin_engine, app_engine, service_engine
):
    found, extra = {}, []
    for login, engine in (
        ("app_user", app_engine),
        ("tod_service", service_engine),
        ("poller_user", admin_engine),
    ):
        async with engine.connect() as conn:
            if login == "poller_user":
                # The test database gives the poller no password. Its grants are what is tested.
                await conn.execute(text("SET LOCAL ROLE poller_user"))
            else:
                assert await conn.scalar(text("SELECT session_user")) == login
            assert await conn.scalar(text("SELECT current_user")) == login
            for table in TABLES:
                ran = ""
                for letter, statement in STATEMENTS.items():
                    if letter == "a" and "r" not in GRANTED[table][login]:
                        # Copying nothing needs the right to read. This needs only the right
                        # to add, and gets as far as the first missing value.
                        statement = "INSERT INTO {t} DEFAULT VALUES"
                    refusal = await _ran(conn, statement.format(t=table))
                    if refusal and "DEFAULT VALUES" in statement and "null value" in refusal:
                        refusal = None
                    assert refusal is None or "permission denied for" in refusal, refusal
                    ran += letter if refusal is None else ""
                listed = "".join(
                    [
                        letter
                        for letter, privilege in PRIVILEGES.items()
                        if await conn.scalar(
                            text("SELECT has_table_privilege(current_user, :t, :p)"),
                            dict(t=table, p=privilege),
                        )
                    ]
                )
                found[table, login] = (ran, listed)
                extra += [
                    (login, table, p)
                    for p in ("TRUNCATE", "REFERENCES", "TRIGGER")
                    if await conn.scalar(
                        text("SELECT has_table_privilege(current_user, :t, :p)"),
                        dict(t=table, p=p),
                    )
                ]
            await conn.rollback()
    assert found == {
        (table, login): (letters, letters)
        for table, logins in GRANTED.items()
        for login, letters in logins.items()
    }
    assert extra == []
    async with admin_engine.connect() as admin:
        secured = await admin.execute(
            text("""SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class
                WHERE relname = ANY(:names) AND relnamespace='public'::regnamespace"""),
            dict(names=list(TABLES)),
        )
        assert dict(secured.all()) == dict.fromkeys(TABLES, True)


async def test_what_was_done_about_an_incident_can_be_added_and_never_changed(
    world, app_session_factory
):
    w = world
    for who in "ab":
        await w["fire"](who, "router", "offline")
    await w["sweep"]()
    (mine,) = await w["seen"]("a")
    async with app_session_factory(str(w["a"]["tenant"])) as person:
        conn = await person.connection()
        assert await conn.scalar(text("SELECT current_user")) == "app_user"
        me = uuid.uuid4()
        await conn.execute(text(ME), dict(me=str(me)))
        await conn.execute(
            text("""INSERT INTO incident_actions(tenant_id,incident_id,actor_id,action,detail)
                VALUES(:t,:i,:actor,'acknowledge','{"by":"operator"}')"""),
            dict(t=w["a"]["tenant"], i=mine["id"], actor=me),
        )
        assert await conn.scalar(text("SELECT count(*) FROM incident_actions")) == 1
        for statement in (
            "UPDATE incident_actions SET action='close'",
            "DELETE FROM incident_actions",
            "TRUNCATE incident_actions",
            # A person reads incidents. Only the sweep writes them in this version.
            "UPDATE incidents SET state='closed', closed_at=now()",
            "DELETE FROM incidents",
            "DELETE FROM incident_alerts",
        ):
            refusal = await _ran(conn, statement)
            assert refusal and "permission denied for" in refusal, (statement, refusal)
    async with w["as_service"]() as service:
        conn = await service.connection()
        for statement in (
            "SELECT 1 FROM incident_actions",
            "UPDATE incident_actions SET action='close'",
            "DELETE FROM incident_actions",
            "DELETE FROM incidents",
            "UPDATE incident_alerts SET role='symptom'",
            "DELETE FROM incident_alerts",
        ):
            refusal = await _ran(conn, statement)
            assert refusal and "permission denied for" in refusal, (statement, refusal)
    assert len(await w["seen"]("b")) == 1


async def test_only_the_system_writes_an_action_with_no_person_and_only_the_named_ones(
    world, app_session_factory
):
    w = world
    for who in "ab":
        await w["fire"](who, "router", "offline")
    await w["sweep"]()
    (mine,) = await w["seen"]("a")
    row = dict(t=w["a"]["tenant"], i=mine["id"])
    act = """INSERT INTO incident_actions(tenant_id,incident_id,actor_id,action)
        VALUES(:t,:i,:actor,:action)"""
    async with w["as_service"]() as service:
        conn = await service.connection()
        assert await conn.scalar(text("SELECT current_user")) == "tod_service"
        for action in ("level_changed", "level_changes_not_recorded"):
            assert await _ran(conn, act, dict(row, actor=None, action=action)) is None
        # Anything a person does needs the person.
        for action in ("acknowledge", "close", "detach", "level_change"):
            refusal = await _ran(conn, act, dict(row, actor=None, action=action))
            assert refusal and "incident_actions_actor" in refusal, (action, refusal)
        await conn.execute(text(act), dict(row, actor=None, action="level_changed"))
        await service.commit()
    me, someone = uuid.uuid4(), uuid.uuid4()
    async with app_session_factory(str(w["a"]["tenant"])) as person:
        conn = await person.connection()
        assert await conn.scalar(text("SELECT current_user")) == "app_user"
        # The API does not name the person yet, so today a person can add nothing at all,
        # under any name. Nothing is open until it does.
        for actor in (me, None):
            refusal = await _ran(conn, act, dict(row, actor=actor, action="level_changed"))
            assert refusal and "row-level security" in refusal, (actor, refusal)
        await conn.execute(text(ME), dict(me=str(me)))
        assert await _ran(conn, act, dict(row, actor=me, action="acknowledge")) is None
        for actor, action in ((None, "level_changed"), (None, "acknowledge"), (someone, "close")):
            refusal = await _ran(conn, act, dict(row, actor=actor, action=action))
            assert refusal and "row-level security" in refusal, (actor, action, refusal)
        # They read what the system wrote, with no person on it.
        written = await conn.execute(text("SELECT actor_id,action FROM incident_actions"))
        assert [tuple(r) for r in written] == [(None, "level_changed")]
    assert len(await w["seen"]("b")) == 1


async def _alert_rows(db, tenant):
    found = await db.execute(
        text("""SELECT d.hostname,a.metric,a.status,a.severity,a.message,a.resolved_at IS NULL,
                a.maintenance_end IS NULL,a.maintenance_due IS NULL,
                cardinality(a.maintenance_sent),a.acknowledged_at IS NULL,a.is_flapping
            FROM alert_events a JOIN devices d ON d.id=a.device_id WHERE a.tenant_id=:t
            ORDER BY d.hostname,a.metric,a.status,a.message"""),
        dict(t=tenant),
    )
    await db.rollback()
    return [tuple(r) for r in found]


@pytest.mark.parametrize("incident_code", ["absent", "working", "rule fails", "sweep fails"])
async def test_alerts_notifications_and_maintenance_do_not_depend_on_incident_code(
    world, monkeypatch, incident_code
):
    """The same story four times. What alerting did must not differ between them."""
    w, a = world, world["a"]
    channel = str(uuid.uuid4())
    told = []

    async def deliver(event, channels, hostname):
        told.append((hostname, event["metric"], event["status"]))
        return {channel}

    for module in (alert_evaluator, maintenance, maintenance_delivery):
        monkeypatch.setattr(module, "AdminAsyncSessionLocal", w["as_service"])
    monkeypatch.setattr("app.services.notification_service.dispatch_notifications", deliver)
    monkeypatch.setattr(maintenance_delivery, "dispatch_notifications", deliver)
    monkeypatch.setattr(alert_evaluator, "publish_event", AsyncMock())
    monkeypatch.setattr(alert_evaluator, "_dispatch_async", REAL_DISPATCH)
    monkeypatch.setattr(
        alert_evaluator,
        "_get_channels_for_tenant",
        AsyncMock(return_value=[{"id": channel, "channel_type": "webhook"}]),
    )
    monkeypatch.setattr("app.services.push_tracker.offline_expected", AsyncMock(return_value=False))
    monkeypatch.setattr("app.services.tunnel_health.in_startup_grace", AsyncMock(return_value=False))  # fmt: skip
    monkeypatch.setattr(alert_evaluator, "_offline_rule_cache", {})

    sweeps, failures = [], []
    real_sweep = incidents.sweep

    async def counted(*args):
        sweeps.append(1)
        try:
            return await real_sweep(*args)
        except Exception:
            failures.append(1)
            raise

    def broken(*args):
        raise RuntimeError("incident code is broken")

    monkeypatch.setattr(incidents, "sweep", counted)
    monkeypatch.setattr(incidents, "INTERVAL", 0.01)
    if incident_code == "rule fails":
        monkeypatch.setattr(incidents, "assign", broken)
    if incident_code == "sweep fails":
        monkeypatch.setattr(incidents, "_PROBE", text("SELECT no_such_column FROM incidents"))
    loop = None if incident_code == "absent" else asyncio.create_task(incidents._run())

    async def swept():
        """Let the incident loop go round at least twice, and alerting's own tasks finish."""
        seen = len(sweeps)
        for _ in range(500):
            await asyncio.sleep(0.01)
            if loop is None or len(sweeps) >= seen + 2:
                return
        pytest.fail("The incident loop stopped")

    web = dict(id=uuid.UUID(int=1), name="web", device_id=a["router"])
    await alert_evaluator.evaluate_check(a["tenant"], web, True)
    await swept()
    await w["window"]("a", "switch")
    await alert_evaluator.evaluate_offline(str(a["switch"]), str(a["tenant"]))
    await swept()
    await alert_evaluator.evaluate_check(a["tenant"], web, False)
    await swept()
    await w["end_window"]("a")
    for _ in range(100):
        # Delivery skips a row another transaction holds at that instant and tries again.
        if await maintenance_delivery.process_one():
            break
        await asyncio.sleep(0.05)
    else:
        pytest.fail("The alert held by maintenance was never delivered")
    await swept()
    if loop:
        assert not loop.done()
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)

    check = "check:" + str(web["id"])
    assert sorted(told) == sorted(
        [
            ("router", check, "firing"),
            ("router", check, "resolved"),
            ("switch", "offline", "firing"),
        ]
    )
    assert await _alert_rows(w["db"], a["tenant"]) == [
        ("router", check, "resolved", "warning", "Check web for router is failing",
         False, True, True, None, True, False),
        ("router", check, "resolved", "warning", "Check web for router is passing again",
         False, True, True, None, True, False),
        ("switch", "offline", "firing", "critical", "Device switch is offline",
         True, False, True, 1, True, False),
    ]  # fmt: skip
    assert await _alert_rows(w["db"], w["b"]["tenant"]) == []
    made = len(await w["seen"]("a"))
    if incident_code == "working":
        assert made == 2 and not failures
    else:
        assert made == 0
    if incident_code == "rule fails":
        assert not failures  # each alert failed alone; the sweep itself went on
    if incident_code == "sweep fails":
        # Every sweep failed. The last may have been cancelled before it got that far.
        assert len(sweeps) - 1 <= len(failures) and failures
    assert await w["seen"]("b") == []


async def _catalogue(db):
    """Everything the migration creates, as the catalogue describes it."""
    names = dict(names=list(TABLES))
    queries = dict(
        columns="""SELECT table_name,column_name,data_type,is_nullable,column_default
            FROM information_schema.columns WHERE table_schema='public' AND table_name=ANY(:names)""",
        constraints="""SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid)
            FROM pg_constraint WHERE conrelid::regclass::text=ANY(:names)""",
        indexes="""SELECT tablename,indexname,indexdef FROM pg_indexes
            WHERE schemaname='public'
              AND (tablename=ANY(:names) OR indexname='alert_events_fired')""",
        policies="""SELECT tablename,policyname,roles::text,cmd,qual,with_check FROM pg_policies
            WHERE tablename=ANY(:names)""",
        grants="""SELECT table_name,grantee,privilege_type FROM information_schema.role_table_grants
            WHERE table_schema='public' AND table_name=ANY(:names)""",
        security="""SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class
            WHERE relname=ANY(:names) AND relnamespace='public'::regnamespace""",
        triggers="""SELECT tgrelid::regclass::text,tgname,pg_get_triggerdef(oid) FROM pg_trigger
            WHERE tgrelid::regclass::text=ANY(:names) AND NOT tgisinternal""",
    )
    return {
        name: sorted(tuple(r) for r in await db.execute(text(query), names))
        for name, query in queries.items()
    }


async def _records(db):
    found = await db.execute(
        text("""SELECT t.name,i.state,i.title,d.hostname,i.rule_version,
                (SELECT array_agg(l.role || ' ' || l.reason || ' ' || a.metric ORDER BY a.metric)
                 FROM incident_alerts l JOIN alert_events a ON a.id=l.alert_id
                 WHERE l.incident_id=i.id AND l.tenant_id=i.tenant_id)
            FROM incidents i JOIN tenants t ON t.id=i.tenant_id
            LEFT JOIN devices d ON d.id=i.root_device_id
            WHERE t.name LIKE 'first-%' OR t.name LIKE 'second-%' ORDER BY 1,3""")
    )
    return [tuple(r) for r in found]


async def test_upgrading_downgrading_and_upgrading_again_leaves_the_same_incidents(
    admin_engine, create_test_tenant, create_test_device
):
    """In one transaction that is rolled back, so the test database keeps its schema."""

    def migrate(conn, action, target):
        cfg = Config()
        cfg.set_main_option("script_location", "alembic")
        cfg.attributes["connection"] = conn
        action(cfg, target)

    async with admin_engine.connect() as conn:
        db = AsyncSession(bind=conn, expire_on_commit=False)
        assert await db.scalar(text("SELECT to_regclass('incidents')"))
        fire = text("""INSERT INTO alert_events
                (device_id,tenant_id,status,severity,metric,message,fired_at,resolved_at)
            VALUES(:d,:t,CAST(:status AS text),'critical',CAST(:m AS text),
                   CAST(:m AS text) || ' on ' || CAST(:name AS text),
                   now() - make_interval(mins => :ago),
                   CASE WHEN CAST(:status AS text)='resolved' THEN now() - interval '1 day' END)""")
        for name in ("first", "second"):
            tenant = await create_test_tenant(db, name=f"{name}-{uuid.uuid4().hex[:6]}")
            for hostname, alerts in (
                ("router", [("offline", "firing", 30), ("cpu_load", "flapping", 20),
                            ("memory", "resolved", 2000)]),
                ("switch", [("offline", "firing", 10)]),
                ("idle", [("offline", "resolved", 3000)]),
            ):  # fmt: skip
                device = await create_test_device(
                    db, tenant.id, hostname=hostname, ip_address="192.0.2.9"
                )
                for metric, status, ago in alerts:
                    await db.execute(
                        fire,
                        dict(d=device.id, t=tenant.id, status=status, m=metric, ago=ago,
                             name=hostname),
                    )  # fmt: skip
        alerts_before = await db.scalar(text("SELECT count(*) FROM alert_events"))
        seen, shapes = [], []
        # From wherever the newest revision is, down past this one and back, twice.
        for action, target in (
            (command.downgrade, "079"),
            (command.upgrade, "080"),
            (command.downgrade, "079"),
            (command.upgrade, "080"),
        ):
            await conn.run_sync(migrate, action, target)
            assert await db.scalar(text("SELECT version_num FROM alembic_version")) == target
            assert await db.scalar(text("SELECT count(*) FROM alert_events")) == alerts_before
            if target == "079":
                for name in (*TABLES, "incidents_live", "incident_alerts_at", "alert_events_fired"):
                    gone = not await db.scalar(
                        text("SELECT to_regclass(CAST(:n AS text))"), dict(n=name)
                    )
                    assert gone, name
                assert not await db.scalar(text("SELECT to_regproc('incident_alert_owner')"))
            else:
                shapes.append(await _catalogue(db))
                seen.append(await _records(db))
        assert shapes[0] == shapes[1]
        assert {table for table, *_ in shapes[0]["columns"]} == set(TABLES)
        assert [name for _, name, _ in shapes[0]["indexes"] if name == "alert_events_fired"]
        assert seen[0] == seen[1]
        # Later revisions still apply on top.
        await conn.run_sync(migrate, command.upgrade, "head")
        # Only what was firing at the upgrade, one incident for each device, in each organization.
        assert [row[1:] for row in seen[0]] == 2 * [
            ("open", "offline on router", "router", 1,
             ["related same_device cpu_load", "trigger first offline"]),
            ("open", "offline on switch", "switch", 1, ["trigger first offline"]),
        ]  # fmt: skip
        assert len({row[0] for row in seen[0]}) == 2
        await conn.rollback()


async def test_an_idle_sweep_costs_the_same_however_long_the_alert_history(world, capsys):
    """What decides how often the sweep may run. The plans are printed for the record."""
    w = world
    db = w["db"]
    await db.execute(
        text("""INSERT INTO tenants(id,name)
            SELECT gen_random_uuid(),'history-' || g FROM generate_series(1,200) g""")
    )

    async def history(first, last):
        await db.execute(
            text("""INSERT INTO alert_events
                    (device_id,tenant_id,status,severity,metric,message,fired_at,resolved_at)
                SELECT :d,:t,'resolved','warning','cpu_load','old',
                       now() - make_interval(mins => 30 + g),now() - make_interval(mins => 29 + g)
                FROM generate_series(CAST(:first AS int),CAST(:last AS int)) g"""),
            dict(d=w["a"]["router"], t=w["a"]["tenant"], first=first, last=last),
        )
        await db.commit()

    async def idle(alerts):
        # The planner is told what the tables hold, as the database does by itself in time.
        for table in ("tenants", "alert_events", "incidents", "incident_alerts"):
            await db.execute(text(f"ANALYZE {table}"))
        await db.commit()
        assert await w["sweep"]() == 0
        async with w["as_service"]() as service:
            # A statement that is only explained takes no parameters: the clock is the database's.
            probe = incidents._PROBE.text.replace(":now", "NULL")
            plan = await service.scalars(text("EXPLAIN (ANALYZE, BUFFERS, TIMING OFF) " + probe))
            plan = "\n".join(plan)
        size = await db.scalar(text("SELECT pg_relation_size('alert_events_fired')"))
        await db.rollback()
        with capsys.disabled():
            print(
                f"\nIdle sweep, 202 organizations, {alerts} alerts, 5,000 closed incidents. "
                f"The index on alert time is {size} bytes.\n{plan}"
            )
        for table in ("alert_events", "incidents", "incident_alerts"):
            assert f"Seq Scan on {table}" not in plan, plan
        # By time, not through the index that leads with the organization: that one would
        # be read from end to end.
        assert "alert_events_fired" in plan, plan
        assert "idx_alert_events_tenant_fired" not in plan, plan
        # The first Buffers line is the whole statement's.
        return sum(int(n) for n in re.findall(r"=(\d+)", plan.split("Buffers:")[1].split("\n")[0]))

    await history(1, 20000)
    # The newest quarter of the history has closed incidents; the rest predates incidents.
    await db.execute(
        text("""WITH made AS (
                INSERT INTO incidents(tenant_id,opened_at,last_activity_at,closed_at,state,title,
                                      rule_version)
                SELECT tenant_id,fired_at,resolved_at,resolved_at + interval '15 minutes','closed',
                       'old',1
                FROM alert_events WHERE message='old' ORDER BY fired_at DESC LIMIT 5000
                RETURNING id,tenant_id,opened_at)
            INSERT INTO incident_alerts(tenant_id,incident_id,alert_id,role,reason,at)
            SELECT m.tenant_id,m.id,a.id,'trigger','first',a.fired_at
            FROM made m JOIN alert_events a ON a.fired_at=m.opened_at AND a.message='old'""")
    )
    await db.commit()
    short = await idle("20,000")
    await history(20001, 100000)
    long = await idle("100,000")
    assert long <= short + 2, (short, long)
    await db.execute(text("DELETE FROM tenants WHERE name LIKE 'history-%'"))
    await db.commit()
    assert await w["seen"]("b") == []


async def test_an_incident_with_five_alerts_and_ten_actions_is_a_few_kilobytes(world, capsys):
    """No expiry is set for incidents. This is what one of them costs to keep."""
    w = world
    for n in range(5):
        await w["fire"]("a", "router", f"check:{uuid.UUID(int=n)}", n)
        await w["fire"]("b", "router", f"check:{uuid.UUID(int=n)}", n)
    assert await w["sweep"](5) == 10
    (mine,) = await w["seen"]("a")
    for n in range(10):
        await w["db"].execute(
            text("""INSERT INTO incident_actions(tenant_id,incident_id,actor_id,action,detail)
                VALUES(:t,:i,:actor,'acknowledge',
                       jsonb_build_object('alert_id',CAST(:alert AS text),'outcome','ok'))"""),
            dict(t=w["a"]["tenant"], i=mine["id"], actor=uuid.uuid4(),
                 alert=str(next(iter(mine["alerts"])))),
        )  # fmt: skip
    await w["db"].commit()
    sizes = {}
    for table, key in zip(TABLES, ("id", "incident_id", "incident_id")):
        sizes[table] = (
            await w["db"].execute(
                text(f"""SELECT count(*),coalesce(sum(pg_column_size(x.*)),0)
                    FROM {table} x WHERE x.{key}=:i"""),
                dict(i=mine["id"]),
            )
        ).one()
    await w["db"].rollback()
    total = sum(size for _, size in sizes.values())
    with capsys.disabled():
        print(f"\nOne incident, row bytes without indexes: {dict(sizes)} total {total}")
    assert [count for count, _ in sizes.values()] == [1, 5, 10]
    assert total < 4096
    assert len(await w["seen"]("b")) == 1


async def test_a_site_that_goes_dark_is_one_incident(world):
    """The upstream is the one a person set. Another organization's equal devices stay apart."""
    w, db = world, world["db"]
    await db.execute(
        text("UPDATE devices SET upstream_id=:up WHERE id=:id"),
        dict(up=w["a"]["router"], id=w["a"]["switch"]),
    )
    await db.commit()
    first = await w["fire"]("a", "switch", "offline", 0)
    second = await w["fire"]("a", "router", "offline", 1)
    for device in ("switch", "router"):
        await w["fire"]("b", device, "offline", 0)
    await w["sweep"](2)
    (one,) = await w["seen"]("a")
    assert one["alerts"] == {first: "trigger first", second: "related downstream_offline"}
    assert len(await w["seen"]("b")) == 2
