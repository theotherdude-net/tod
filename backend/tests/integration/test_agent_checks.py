"""Service checks reach only the agents an organization names, and only their results return."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.middleware.rate_limit import setup_rate_limiting
from app.routers import agents

from .test_agent_telemetry import enroll

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
KINDS = ["dns", "http", "tcp"]


@pytest_asyncio.fixture
async def stack(admin_session, service_engine, monkeypatch, create_test_tenant, create_test_device):
    """Two organizations. The first has two paired agents, the second has one.

    The routes run as the service role, as they do in an installation, so a missing grant fails here.
    """
    monkeypatch.setattr(
        agents, "AdminAsyncSessionLocal", async_sessionmaker(service_engine, expire_on_commit=False)
    )
    db = admin_session
    mine = await enroll(db, create_test_tenant, create_test_device)
    theirs = await enroll(db, create_test_tenant, create_test_device, "192.0.2.12")
    second = await db.scalar(
        text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds)
            VALUES(:tenant,'second',60) RETURNING id"""),
        mine,
    )
    tokens = {}
    for agent in (mine["agent"], second, theirs["agent"]):
        tokens[agent] = f"fixture-agent-token-{agent.hex}"
        await db.execute(
            text("UPDATE remote_agents SET digest=:digest WHERE id=:id"),
            dict(id=agent, digest=hashlib.sha256(tokens[agent].encode()).hexdigest()),
        )
    await db.commit()

    async def check(tenant, agents_named, name=None, **values):
        row = dict(
            dict(kind="tcp", target="192.0.2.50", port=443, options={}, enabled=True),
            **values,
            tenant=tenant,
            name=name or uuid4().hex,
            agents=list(agents_named),
        )
        row["options"] = json.dumps(row["options"])
        uid = await db.scalar(
            text("""INSERT INTO checks(tenant_id,name,kind,target,port,options,agents,enabled)
                VALUES(:tenant,:name,:kind,:target,:port,CAST(:options AS jsonb),
                       CAST(:agents AS uuid[]),:enabled) RETURNING id"""),
            row,
        )
        await db.commit()
        return uid

    app = FastAPI()
    app.include_router(agents.router, prefix="/api")
    setup_rate_limiting(app)
    transport = ASGITransport(app=app, client=(str(IPv6Address(uuid4().int)), 1))
    async with AsyncClient(transport=transport, base_url="http://test") as client:

        async def post(agent, path, body, token=None):
            return await client.post(
                f"/api/agents/{agent}/{path}",
                json=body,
                headers={"Authorization": f"Agent {token or tokens[agent]}"},
            )

        async def listed(tenant):
            app.dependency_overrides[agents.admin] = lambda: None
            reply = await client.get(f"/api/tenants/{tenant}/agents")
            assert reply.status_code == 200, reply.text
            return {row["id"]: row for row in reply.json()}

        async def stored():
            await db.rollback()
            rows = await db.execute(
                text("""SELECT tenant_id,check_id,vantage_id,state,latency_ms,detail
                    FROM check_results ORDER BY at""")
            )
            return [dict(r._mapping) for r in rows]

        yield dict(
            db=db,
            mine=mine,
            theirs=theirs,
            second=second,
            check=check,
            post=post,
            listed=listed,
            stored=stored,
        )
    from app.database import app_engine, engine

    await app_engine.dispose()
    await engine.dispose()


BEAT = dict(queued=0, dropped=0, version="10.0.0")


def result(check, state="ok", **values):
    return dict(
        dict(
            check_id=str(check),
            at=datetime.now(UTC).isoformat(),
            state=state,
            latency_ms=1.5,
            loss_pct=None,
            detail={"address": "192.0.2.50"},
        ),
        **values,
    )


async def test_agent_isolation_tasks_hold_only_its_own_enabled_checks(stack):
    s = stack
    agent, tenant, other = s["mine"]["agent"], s["mine"]["tenant"], s["theirs"]["tenant"]
    wanted = await s["check"](
        tenant,
        [agent],
        kind="http",
        target="http://192.0.2.50/health",
        port=None,
        options={"method": "HEAD", "status": 204},
    )
    await s["check"](tenant, [agent], enabled=False)
    await s["check"](tenant, [s["second"]])
    await s["check"](tenant, [])
    foreign = await s["check"](other, [s["theirs"]["agent"]])
    # Another organization names this agent. It must never receive that check.
    await s["check"](other, [agent])

    reply = await s["post"](agent, "heartbeat", BEAT)
    assert reply.status_code == 200, reply.text
    assert reply.json()["probes"] == [
        dict(
            id=str(wanted),
            kind="http",
            target="http://192.0.2.50/health",
            port=None,
            options={"method": "HEAD", "status": 204},
            interval_s=60,
            timeout_s=5,
        )
    ]
    theirs = (await s["post"](s["theirs"]["agent"], "heartbeat", BEAT)).json()["probes"]
    assert [p["id"] for p in theirs] == [str(foreign)]
    # An agent with nothing assigned is told so with an empty list.
    await s["db"].execute(text("UPDATE checks SET enabled=false"))
    await s["db"].commit()
    assert (await s["post"](agent, "heartbeat", BEAT)).json()["probes"] == []


async def test_agent_bounds_at_most_100_checks_are_sent(stack):
    s = stack
    agent = s["mine"]["agent"]
    # Written past the API, which refuses the 101st.
    for _ in range(101):
        await s["check"](s["mine"]["tenant"], [agent])
    probes = (await s["post"](agent, "heartbeat", BEAT)).json()["probes"]
    assert len(probes) == 100
    assert [p["id"] for p in probes] == sorted(p["id"] for p in probes)
    four = [result(probes[0]["id"]) for _ in range(4)]
    assert (await s["post"](agent, "results", dict(probes=four))).status_code == 422
    assert await s["stored"]() == []


async def test_old_agent_with_new_server(stack):
    """An agent from before service checks sends no capabilities and reads the keys it knows."""
    s = stack
    agent, tenant = s["mine"]["agent"], s["mine"]["tenant"]
    await s["check"](tenant, [agent])
    reply = await s["post"](agent, "heartbeat", BEAT)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["targets"] == {str(s["mine"]["device"]): s["mine"]["address"]}
    assert (body["checks"], body["interval"]) == ([], 60)
    row = (await s["listed"](tenant))[str(agent)]
    assert row["capabilities"] is None
    assert row["agent_version"] == "10.0.0"
    # Its deliveries carry no service check results and are accepted as before.
    reply = await s["post"](agent, "results", dict(readings=[], checks=[]))
    assert (reply.status_code, reply.json()) == (200, dict(received=0, inserted=0))
    assert await s["stored"]() == []


async def test_capabilities_round_trip(stack):
    s = stack
    agent, tenant = s["mine"]["agent"], s["mine"]["tenant"]
    reply = await s["post"](agent, "heartbeat", dict(BEAT, capabilities=KINDS))
    assert reply.status_code == 200, reply.text
    rows = await s["listed"](tenant)
    assert rows[str(agent)]["capabilities"] == KINDS
    assert rows[str(s["second"])]["capabilities"] is None
    # A heartbeat without the field says nothing new. One with an empty list does.
    await s["post"](agent, "heartbeat", BEAT)
    assert (await s["listed"](tenant))[str(agent)]["capabilities"] == KINDS
    await s["post"](agent, "heartbeat", dict(BEAT, capabilities=[]))
    assert (await s["listed"](tenant))[str(agent)]["capabilities"] == []
    # A newer agent may name a kind this server does not know yet.
    assert (
        await s["post"](agent, "heartbeat", dict(BEAT, capabilities=["tcp", "later"]))
    ).status_code == 200
    # The longest list the column holds is accepted and stored whole.
    longest = [f"k{n:015d}" for n in range(12)]
    assert (
        await s["post"](agent, "heartbeat", dict(BEAT, capabilities=longest))
    ).status_code == 200
    assert (await s["listed"](tenant))[str(agent)]["capabilities"] == longest
    await s["post"](agent, "heartbeat", dict(BEAT, capabilities=["tcp", "later"]))
    for bad in ("tcp", ["tcp"] * 13, ["two words"], [1], [{"kind": "tcp"}], ["x" * 17], ["TCP"]):
        reply = await s["post"](agent, "heartbeat", dict(BEAT, capabilities=bad))
        assert reply.status_code == 422, bad
    assert (await s["listed"](tenant))[str(agent)]["capabilities"] == ["tcp", "later"]
    # The other organization's list shows only its own agent.
    assert list(await s["listed"](s["theirs"]["tenant"])) == [str(s["theirs"]["agent"])]


async def test_agent_isolation_results_are_stored_only_for_its_assigned_checks(stack):
    s = stack
    agent, tenant = s["mine"]["agent"], s["mine"]["tenant"]
    assigned = await s["check"](tenant, [agent])
    colleague = await s["check"](tenant, [s["second"]])
    foreign = await s["check"](s["theirs"]["tenant"], [s["theirs"]["agent"]])
    trap = await s["check"](s["theirs"]["tenant"], [agent])
    disabled = await s["check"](tenant, [agent], enabled=False)

    sent = [result(assigned, "fail", latency_ms=None, detail={"reason": "The check timed out."})]
    reply = await s["post"](agent, "results", dict(probes=sent))
    assert (reply.status_code, reply.json()) == (200, dict(received=1, inserted=1))
    for unassigned in (colleague, foreign, trap, disabled, uuid4()):
        reply = await s["post"](agent, "results", dict(probes=[result(unassigned)]))
        assert (reply.status_code, reply.json()) == (200, dict(received=1, inserted=0))
    # The organization and the place come from the agent's own token, never from the request.
    for forged in (
        dict(tenant_id=str(s["theirs"]["tenant"])),
        dict(vantage_id=str(s["theirs"]["agent"])),
    ):
        reply = await s["post"](agent, "results", dict(probes=[result(foreign, **forged)]))
        assert reply.status_code == 422
    reply = await s["post"](
        agent, "results", dict(probes=[result(foreign)], tenant_id=str(s["theirs"]["tenant"]))
    )
    assert reply.status_code == 422
    # One agent's token does not speak for another agent.
    token = f"fixture-agent-token-{agent.hex}"
    reply = await s["post"](s["second"], "results", dict(probes=[result(colleague)]), token)
    assert reply.status_code == 401
    for state in ("down", "OK", ""):
        reply = await s["post"](agent, "results", dict(probes=[result(assigned, state)]))
        assert reply.status_code == 422, state
    # A lost reply repeats the request. The result is stored once.
    reply = await s["post"](agent, "results", dict(probes=sent))
    assert (reply.status_code, reply.json()) == (200, dict(received=1, inserted=0))
    old = result(assigned, at=(datetime.now(UTC) - timedelta(days=8)).isoformat())
    reply = await s["post"](agent, "results", dict(probes=[old]))
    assert reply.json() == dict(received=1, inserted=0)

    assert await s["stored"]() == [
        dict(
            tenant_id=tenant,
            check_id=assigned,
            vantage_id=agent,
            state="fail",
            latency_ms=None,
            detail={"reason": "The check timed out."},
        )
    ]


async def test_an_oversized_detail_is_stored_as_the_note_and_holds_up_nothing(stack):
    s = stack
    agent, tenant = s["mine"]["agent"], s["mine"]["tenant"]
    first, second = await s["check"](tenant, [agent]), await s["check"](tenant, [agent])
    sent = [
        result(first, "fail", latency_ms=None, detail={"reason": "x" * 9000}),
        result(second, "fail", latency_ms=None, detail={"reason": "The check timed out."}),
    ]
    reply = await s["post"](agent, "results", dict(probes=sent))
    assert (reply.status_code, reply.json()) == (200, dict(received=2, inserted=2))
    stored = {row["check_id"]: row["detail"] for row in await s["stored"]()}
    assert stored == {
        first: {"note": "The detail could not be stored."},
        second: {"reason": "The check timed out."},
    }


async def test_revoked_agent_gets_no_tasks_and_its_results_are_refused(stack):
    s = stack
    agent, tenant = s["mine"]["agent"], s["mine"]["tenant"]
    assigned = await s["check"](tenant, [agent])
    assert (await s["post"](agent, "heartbeat", dict(BEAT, capabilities=KINDS))).status_code == 200
    # Revocation as the API performs it, then with the token digest left in place.
    for change in (
        "UPDATE remote_agents SET pairing_digest=NULL,digest=NULL,revoked_at=now() WHERE id=:id",
        "UPDATE remote_agents SET digest=:digest WHERE id=:id",
    ):
        digest = hashlib.sha256(f"fixture-agent-token-{agent.hex}".encode()).hexdigest()
        await s["db"].execute(text(change), dict(id=agent, digest=digest))
        await s["db"].commit()
        reply = await s["post"](agent, "heartbeat", dict(BEAT, capabilities=KINDS))
        assert reply.status_code == 401
        assert "probes" not in reply.json()
        reply = await s["post"](agent, "results", dict(probes=[result(assigned)]))
        assert reply.status_code == 401
    assert await s["stored"]() == []
    # The other agents carry on.
    assert (await s["post"](s["second"], "heartbeat", BEAT)).status_code == 200
