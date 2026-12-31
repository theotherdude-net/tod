"""Reading check results: the window, the limit, and expiry for results an agent sent."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.services.telemetry_retention import sweep

from .test_check_results import NOW, made, result  # noqa: F401
from .test_checks_api import PING, api  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ADD = text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state,detail)
    SELECT CAST(:newest AS timestamptz) - make_interval(secs => n),:t,:c,
        CASE WHEN n % 2 = 0 THEN CAST(:agent AS uuid) END,'ok',CAST(:detail AS jsonb)
    FROM generate_series(1,CAST(:rows AS integer)) n""")
ONE = text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state)
    VALUES(:at,:t,:c,:v,'ok')""")


async def _check(a, **more):
    agent = str(a["agents"]["mine"])
    made_ = await a["make"](agents=[agent], **more)
    assert made_.status_code == 201, made_.text
    return made_.json()["id"], agent


async def test_check_results_api(api):  # noqa: F811
    """The server's results and an agent's are read through one window of 30 days."""
    a = api
    check, agent = await _check(a)
    other, _ = await _check(a, name="other")
    now = datetime.now(UTC).replace(microsecond=0)
    p = dict(t=a["owner"]["tenant_id"], c=check)
    inside, outside = timedelta(days=30) - timedelta(hours=1), timedelta(days=30, hours=1)
    for age, place in (
        (timedelta(minutes=1), None),
        (timedelta(minutes=2), agent),
        (inside, None),
        (inside + timedelta(minutes=1), agent),
        (outside, None),
        (outside + timedelta(minutes=1), agent),
    ):
        await a["db"].execute(ONE, dict(p, at=now - age, v=place))
    await a["db"].execute(ONE, dict(p, c=other, at=now - timedelta(minutes=3), v=None))
    await a["db"].commit()

    async def read(who, **params):
        reply = await a["call"]("GET", f"/{check}/results", who=who, params=params)
        assert reply.status_code == 200, reply.text
        return [(datetime.fromisoformat(r["at"]), r["vantage_id"]) for r in reply.json()["items"]]

    wanted = [
        (now - timedelta(minutes=1), None),
        (now - timedelta(minutes=2), agent),
        (now - inside, None),
        (now - inside - timedelta(minutes=1), agent),
    ]
    reader = await a["key"]("alerts:read", "devices:read")
    for who in (a["viewer"], a["operator"], a["owner"], reader):
        # Newest first, nothing past 30 days from either place, nothing of another check.
        assert await read(who) == wanted
    # The limit cuts the oldest, and no limit reaches behind the window.
    assert await read(a["viewer"], limit=3) == wanted[:3]
    assert await read(a["viewer"], limit=500) == wanted
    stored = await a["db"].scalar(
        text("SELECT count(*) FROM check_results WHERE check_id=:c"), dict(c=check)
    )
    assert stored == 6


async def test_check_results_isolation(api):  # noqa: F811
    """Two organizations check one target under one name, each from its own agent."""
    a = api
    mine, agent = await _check(a)
    there = dict(who=a["other"], tenant=a["other"]["tenant_id"])
    theirs = await a["call"]("POST", json=PING | dict(agents=[str(a["agents"]["theirs"])]), **there)
    assert theirs.status_code == 201, theirs.text
    theirs = theirs.json()["id"]
    now = datetime.now(UTC).replace(microsecond=0)
    for tenant, check, place, age in (
        (a["owner"]["tenant_id"], mine, None, 1),
        (a["owner"]["tenant_id"], mine, agent, 2),
        (a["other"]["tenant_id"], theirs, None, 3),
        (a["other"]["tenant_id"], theirs, str(a["agents"]["theirs"]), 4),
    ):
        await a["db"].execute(
            ONE, dict(t=tenant, c=check, v=place, at=now - timedelta(minutes=age))
        )
    await a["db"].commit()

    async def places(check, **who):
        reply = await a["call"]("GET", f"/{check}/results", **who)
        assert reply.status_code == 200, reply.text
        return [r["vantage_id"] for r in reply.json()["items"]]

    assert await places(mine, who=a["viewer"]) == [None, agent]
    assert await places(theirs, **there) == [None, str(a["agents"]["theirs"])]
    # The other organization's check is not found here, and this organization is refused there.
    reader = await a["key"]("alerts:read", "devices:read")
    for who in (a["viewer"], a["owner"], reader):
        assert (await a["call"]("GET", f"/{theirs}/results", who=who)).status_code == 404
        refused = await a["call"]("GET", f"/{theirs}/results", who=who, tenant=there["tenant"])
        assert refused.status_code == 403
    assert (await a["call"]("GET", f"/{mine}/results", **there)).status_code == 404
    assert (await a["call"]("GET", f"/{mine}/results", who=a["other"])).status_code == 403
    # Each list shows one check, with its own places only.
    for who, check in ((dict(who=a["viewer"]), mine), (there, theirs)):
        listed = (await a["call"]("GET", **who)).json()["items"]
        assert [c["id"] for c in listed] == [check]


async def test_check_results_bounds(api):  # noqa: F811
    """No request reads more than 500 results, however many are stored or asked for."""
    a = api
    check, agent = await _check(a)
    now = datetime.now(UTC).replace(microsecond=0)
    # The largest detail the table takes, on every row.
    detail = '{"reason":"' + "x" * 4000 + '"}'
    p = dict(t=a["owner"]["tenant_id"], c=check, agent=agent, newest=now, detail=detail)
    await a["db"].execute(ADD, dict(p, rows=500))
    await a["db"].commit()

    async def read(**params):
        return await a["call"]("GET", f"/{check}/results", who=a["viewer"], params=params)

    def ages(reply):
        return [(now - datetime.fromisoformat(r["at"])).seconds for r in reply.json()["items"]]

    # A page that is exactly full holds every row.
    assert ages(await read(limit=500)) == list(range(1, 501))
    # One row more, and the largest page stays at 500: the oldest is left out.
    await a["db"].execute(ADD, dict(p, rows=1, newest=now - timedelta(seconds=500)))
    await a["db"].commit()
    full = await read(limit=500)
    assert ages(full) == list(range(1, 501))
    assert {r["vantage_id"] for r in full.json()["items"]} == {None, agent}
    # About 4 KiB a row at most.
    assert len(full.content) < 500 * 4400
    for over in (501, 5000, 0, -1):
        assert (await read(limit=over)).status_code == 422, over
    # Asking for nothing in particular gets 100.
    assert ages(await read()) == list(range(1, 101))


async def test_agent_check_results_retention(made, service_engine):  # noqa: F811
    """What an agent sent expires by its organization's period, and only there."""
    s, a, b = made, made["a"], made["b"]
    db = s["db"]
    old = NOW - timedelta(days=3)
    for who in (a, b):
        for place in (who["agent"], None):
            await db.execute(
                text("""WITH new AS (
                    INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state)
                    VALUES(:at,:t,:c,:v,'ok') RETURNING check_results.*)
                  INSERT INTO telemetry_usage AS u (tenant_id,source,day,rows,bytes)
                  SELECT tenant_id,'check',(at AT TIME ZONE 'UTC')::date,count(*),100
                  FROM new GROUP BY 1,3
                  ON CONFLICT (tenant_id,source,day)
                  DO UPDATE SET rows=u.rows+excluded.rows,bytes=u.bytes+excluded.bytes"""),
                dict(at=old, t=who["tenant"], c=who["both"], v=place),
            )
    await db.execute(
        text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,'check',2)"),
        dict(t=a["tenant"]),
    )
    await db.commit()
    # Fresh results from each agent, through the store the agent route uses.
    for who in ("a", "b"):
        assert await s["store"](who, s[who]["agent"], [result(s[who]["both"])]) == 1
    async with service_engine.connect() as connection:
        removed = await sweep(connection, NOW)
    assert [(d.tenant_id, d.source, d.rows, d.reason) for d in removed] == [
        (a["tenant"], "check", 2, "expired")
    ]

    async def places(who):
        found = await db.execute(
            text("""SELECT vantage_id,at FROM check_results WHERE tenant_id=:t
                ORDER BY at,vantage_id NULLS FIRST"""),
            dict(t=s[who]["tenant"]),
        )
        return [tuple(r) for r in found]

    assert await places("a") == [(a["agent"], NOW)]
    # The other organization keeps the default 30 days, from its agent and from the server.
    assert await places("b") == [(None, old), (b["agent"], old), (b["agent"], NOW)]
