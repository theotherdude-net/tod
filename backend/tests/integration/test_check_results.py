"""Check results: whose are stored, how much of each, and how long they are kept."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.services import check_results
from app.services.telemetry_retention import sweep

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime.now(UTC).replace(microsecond=0)


def result(check, minutes_ago=0, state="ok", detail=None, **more):
    at = NOW - timedelta(minutes=minutes_ago)
    return dict(check_id=str(check), at=at.isoformat(), state=state, detail=detail or {}) | more


@pytest_asyncio.fixture
async def made(admin_session, service_engine):
    db = admin_session
    s = dict(db=db)
    for who in ("a", "b"):
        tenant = uuid4()
        await db.execute(
            text("INSERT INTO tenants(id,name) VALUES(:id,:name)"),
            dict(id=tenant, name=str(tenant)),
        )
        agent = await db.scalar(
            text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,digest)
                VALUES(:t,'agent',60,:digest) RETURNING id"""),
            dict(t=tenant, digest=uuid4().hex * 2),
        )
        s[who] = dict(tenant=tenant, agent=agent)
        for name, server, agents, enabled in (
            ("both", True, [agent], True),
            ("server", True, [], True),
            ("remote", False, [agent], True),
            ("off", True, [agent], False),
        ):
            s[who][name] = await db.scalar(
                text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents,enabled)
                    VALUES(:t,:name,'ping','192.0.2.1',:server,:agents,:enabled) RETURNING id"""),
                dict(t=tenant, name=name, server=server, agents=agents, enabled=enabled),
            )
    await db.commit()

    async def store(who, vantage, results):
        async with service_engine.begin() as service:
            # A superuser here would hide a missing grant.
            assert await service.scalar(text("SELECT current_user")) == "tod_service"
            return await check_results.store(service, s[who]["tenant"], vantage, results)

    async def rows(who, check=None):
        found = await db.execute(
            text("""SELECT check_id,vantage_id,state,detail FROM check_results
                WHERE tenant_id=:t AND (CAST(:c AS uuid) IS NULL OR check_id=:c) ORDER BY at"""),
            dict(t=s[who]["tenant"], c=check),
        )
        return [tuple(r) for r in found]

    s.update(store=store, rows=rows)
    yield s
    for who in ("a", "b"):
        await db.execute(text("DELETE FROM tenants WHERE id=:id"), dict(id=s[who]["tenant"]))
    await db.execute(text("DELETE FROM ingest_gaps WHERE kind='storage_limit' AND stream='check'"))
    await db.commit()


async def test_only_results_this_place_was_asked_for_are_stored(made):
    s, a, b = made, made["a"], made["b"]
    sent = [result(a[name]) for name in ("both", "server", "remote", "off")]
    sent += [result(b["both"]), result(uuid4())]
    assert await s["store"]("a", None, sent) == 2
    assert await s["store"]("a", a["agent"], sent) == 2
    # Another organization's agent is not a place for these checks.
    assert await s["store"]("a", b["agent"], sent) == 0
    assert await s["store"]("b", a["agent"], sent) == 0
    assert sorted(await s["rows"]("a"), key=str) == sorted(
        [
            (a["both"], None, "ok", {}),
            (a["server"], None, "ok", {}),
            (a["both"], a["agent"], "ok", {}),
            (a["remote"], a["agent"], "ok", {}),
        ],
        key=str,
    )
    assert await s["rows"]("b") == []


@pytest.mark.parametrize(
    "bad",
    [
        dict(state="up"),
        dict(latency_ms=-1),
        dict(loss_pct=101),
        dict(at=(NOW + timedelta(hours=1)).isoformat()),
        dict(at=(NOW - timedelta(days=2)).isoformat()),
        dict(at="yesterday"),
        dict(detail="text"),
        dict(check_id="not-a-check"),
    ],
)
async def test_a_bad_result_is_skipped_and_the_rest_are_stored(made, bad):
    s, a = made, made["a"]
    assert await s["store"]("a", None, [result(a["both"]) | bad, result(a["server"])]) == 1
    assert [r[0] for r in await s["rows"]("a")] == [a["server"]]


async def test_detail_is_stored_when_it_matters(made):
    s, a = made, made["a"]
    one, two, down = dict(expires="2030-01-01"), dict(expires="2031-01-01"), dict(reason="timeout")
    for minutes, state, detail in (
        (9, "ok", one),
        (8, "ok", one),
        (7, "ok", two),
        (6, "fail", down),
        (5, "fail", down),
        (4, "ok", two),
        (3, "ok", two),
    ):
        assert await s["store"]("a", None, [result(a["both"], minutes, state, detail)]) == 1
    # The agent's first result is not compared with the server's.
    assert await s["store"]("a", a["agent"], [result(a["both"], 2, "ok", two)]) == 1
    assert [r[3] for r in await s["rows"]("a", a["both"])] == [
        one,
        {},
        two,
        down,
        down,
        two,
        {},
        two,
    ]
    big = dict(text="x" * 5000)
    assert await s["store"]("a", None, [result(a["server"], 1, "fail", big)]) == 1
    assert [r[3] for r in await s["rows"]("a", a["server"])] == [check_results.UNSTORABLE]


async def test_a_result_delivered_twice_is_stored_once_and_counted_once(made):
    s, a = made, made["a"]
    sent = [result(a["both"], 3, "fail", dict(reason="refused")), result(a["both"], 2)]
    assert await s["store"]("a", None, sent) == 2
    assert await s["store"]("a", None, sent + [result(a["both"], 1)]) == 1
    # The same moment from another place is another result.
    assert await s["store"]("a", a["agent"], sent) == 2
    assert len(await s["rows"]("a")) == 5
    used = await s["db"].execute(
        text(
            "SELECT sum(rows),sum(bytes) FROM telemetry_usage WHERE tenant_id=:t AND source='check'"
        ),
        dict(t=a["tenant"]),
    )
    rows, size = used.one()
    assert rows == 5 and size > 0
    with pytest.raises(ValueError):
        await s["store"]("a", None, [result(a["both"])] * (check_results.BATCH + 1))


async def test_results_expire_per_organization_and_the_storage_limit_is_recorded(
    made, service_engine
):
    s, a, b = made, made["a"], made["b"]
    db = s["db"]
    for who in (a, b):
        await db.execute(
            text("""WITH new AS (
                INSERT INTO check_results(at,tenant_id,check_id,state)
                VALUES(:at,:t,:c,'ok') RETURNING check_results.*)
              INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
              SELECT tenant_id,'check',(at AT TIME ZONE 'UTC')::date,count(*),100 FROM new GROUP BY 1,3"""),
            dict(at=NOW - timedelta(days=3), t=who["tenant"], c=who["both"]),
        )
    await db.execute(
        text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,'check',2)"),
        dict(t=a["tenant"]),
    )
    await db.execute(
        text("""INSERT INTO telemetry_retention(tenant_id,source,days,max_bytes)
            VALUES(:t,'check',30,50)"""),
        dict(t=b["tenant"]),
    )
    await db.commit()
    assert await s["store"]("a", None, [result(a["both"])]) == 1
    async with service_engine.connect() as connection:
        removed = await sweep(connection, NOW)
    assert sorted((d.tenant_id, d.source, d.rows, d.reason) for d in removed) == sorted(
        [(a["tenant"], "check", 1, "expired"), (b["tenant"], "check", 1, "storage_limit")]
    )
    assert len(await s["rows"]("a")) == 1 and await s["rows"]("b") == []
    gaps = await db.execute(
        text(
            "SELECT tenant_id,dropped_samples FROM ingest_gaps WHERE kind='storage_limit' AND stream='check'"
        )
    )
    assert gaps.all() == [(b["tenant"], 1)]
    # No fixed period removes what an organization chose to keep.
    assert not await db.scalar(
        text("""SELECT count(*) FROM timescaledb_information.jobs
            WHERE proc_name='policy_retention' AND hypertable_name='check_results'""")
    )


async def test_people_read_results_and_only_the_service_writes_them(made, app_session_factory):
    s, a = made, made["a"]
    assert await s["store"]("a", None, [result(a["both"], 1, "fail", dict(reason="timeout"))]) == 1
    for table, service, people in (
        ("check_results", "SELECT,INSERT,DELETE", "SELECT"),
        ("checks", "SELECT", "SELECT,INSERT,UPDATE,DELETE"),
    ):
        for role, wanted in (("tod_service", service), ("app_user", people)):
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                # People hold a hypertable column by column, so the question is asked of
                # every column: all of them for a privilege held, none for one that is not.
                every, some = (
                    await s["db"].execute(
                        text(
                            "SELECT has_table_privilege(:r,:t,:p), has_table_privilege(:r,:t,:p)"
                            if privilege == "DELETE"
                            else """SELECT bool_and(has_column_privilege(:r,attrelid,attname,:p)),
                                has_any_column_privilege(:r,:t,:p) FROM pg_attribute
                                WHERE attrelid=CAST(:t AS regclass) AND attnum>0 AND NOT attisdropped"""
                        ),
                        dict(r=role, t=table, p=privilege),
                    )
                ).one()
                held = privilege in wanted.split(",")
                assert (every, some) == (held, held), (role, table, privilege)
        assert not await s["db"].scalar(
            text("SELECT has_table_privilege('poller_user',:t,'INSERT,UPDATE,DELETE')"),
            dict(t=table),
        )
    async with app_session_factory() as app:
        for who, seen in (("a", 1), ("b", 0)):
            await app.execute(
                text("SELECT set_config('app.current_tenant',:t,true)"),
                dict(t=str(s[who]["tenant"])),
            )
            assert await app.scalar(text("SELECT count(*) FROM check_results")) == seen
            await app.rollback()


async def test_a_result_from_the_broker_is_stored_for_the_server_and_only_under_its_subject(
    made, service_engine
):
    s, a, b = made, made["a"], made["b"]

    async def deliver(tenant, check, body_tenant=None, data=None):
        body = result(check, state="fail") | dict(tenant_id=str(body_tenant or tenant))
        msg = SimpleNamespace(
            subject=f"device.checks.{tenant}.{check}", data=data or json.dumps(body).encode()
        )
        async with service_engine.begin() as service:
            assert await service.scalar(text("SELECT current_user")) == "tod_service"
            assert await check_results.write(service, msg) is None

    await deliver(a["tenant"], a["server"])
    await deliver(a["tenant"], a["server"])  # delivered twice, stored once
    await deliver(a["tenant"], a["remote"])  # the server is not a place this check names
    await deliver(b["tenant"], a["both"])  # another organization's subject
    await deliver(a["tenant"], a["both"], body_tenant=b["tenant"])  # body disagrees
    await deliver(a["tenant"], a["both"], data=b"not json")  # dropped, not retried for ever
    assert await s["rows"]("a") == [(a["server"], None, "fail", {})]
    assert await s["rows"]("b") == []
