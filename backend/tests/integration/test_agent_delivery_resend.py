"""A delivery whose service check results cannot be stored is sent again. Nothing is kept twice."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.routers import agents

from .test_agent_checks import result, stack  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
COUNTS = text("""SELECT
    (SELECT count(*) FROM integration_observations WHERE tenant_id=:tenant AND subject LIKE 'snmp:%'),
    (SELECT count(*) FROM integration_observations WHERE tenant_id=:tenant AND subject LIKE 'check:%'),
    (SELECT count(*) FROM snmp_metrics WHERE tenant_id=:tenant AND device_id=:device),
    (SELECT count(*) FROM interface_metrics WHERE tenant_id=:tenant AND device_id=:device),
    (SELECT count(*) FROM check_results WHERE tenant_id=:tenant)""")


async def test_resend_after_failed_check_results_stores_readings_once(stack, monkeypatch):  # noqa: F811
    s = stack
    mine, db = s["mine"], s["db"]
    agent, tenant = mine["agent"], mine["tenant"]
    await db.execute(
        text("""UPDATE remote_agents SET checks='["disk"]' WHERE id=:agent"""), dict(agent=agent)
    )
    await db.commit()
    assigned = await s["check"](tenant, [agent])
    at = datetime.now(UTC).isoformat()
    delivery = dict(
        readings=[
            dict(
                device=str(mine["device"]),
                address=mine["address"],
                at=at,
                uptime_ticks=123400,
                interfaces=[dict(name="ether1", rx=10, tx=20), dict(name="ether2", rx=30, tx=40)],
            )
        ],
        checks=[dict(name="disk", at=at, state="OK", output="fine", perfdata="")],
        probes=[result(assigned)],
    )

    async def counts():
        await db.rollback()
        return tuple((await db.execute(COUNTS, mine)).one())

    assert await counts() == (0, 0, 0, 0, 0)

    async def broken(*_):
        raise RuntimeError("fixture: the check result store is unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(agents.check_results, "store", broken)
        with pytest.raises(RuntimeError, match="fixture"):
            await s["post"](agent, "results", delivery)
    # The readings and the old-style check went in through the other session and stayed.
    assert await counts() == (1, 1, 1, 2, 0)

    # The agent got no answer, so it sends the same delivery again.
    reply = await s["post"](agent, "results", delivery)
    assert (reply.status_code, reply.json()) == (200, dict(received=3, inserted=1))
    assert await counts() == (1, 1, 1, 2, 1)
    # And once more after a lost reply: nothing new at all.
    reply = await s["post"](agent, "results", delivery)
    assert (reply.status_code, reply.json()) == (200, dict(received=3, inserted=0))
    assert await counts() == (1, 1, 1, 2, 1)
