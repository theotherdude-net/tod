"""What an agent could not hold in its queue is counted where an administrator reads it."""

import pytest

from .test_agent_checks import BEAT, stack  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_agent_queue_loss_bounds(stack):  # noqa: F811
    s = stack
    agent, tenant = s["mine"]["agent"], s["mine"]["tenant"]

    async def shown(of=tenant):
        return {
            uid: (row["queued"], row["dropped"]) for uid, row in (await s["listed"](of)).items()
        }

    # A full queue that has pushed out 17 results, as the agent reports it.
    reply = await s["post"](agent, "heartbeat", dict(BEAT, queued=2000, dropped=17))
    assert reply.status_code == 200, reply.text
    assert (await shown())[str(agent)] == (2000, 17)
    for depth in (2001, 144_000, 4_000_000):
        reply = await s["post"](agent, "heartbeat", dict(BEAT, queued=depth, dropped=17))
        assert reply.status_code == 200, reply.text
        assert (await shown())[str(agent)] == (depth, 17)
    # The count is the agent's running total, so the next report replaces it.
    await s["post"](agent, "heartbeat", dict(BEAT, queued=3, dropped=40))
    assert (await shown())[str(agent)] == (3, 40)
    for bad in (dict(queued=4_000_001), dict(queued=-1), dict(dropped=-1), dict(dropped=2**31)):
        assert (await s["post"](agent, "heartbeat", dict(BEAT, **bad))).status_code == 422, bad
    assert (await shown())[str(agent)] == (3, 40)
    # One agent's loss is not another's, in this organization or the next.
    theirs = s["theirs"]["agent"]
    await s["post"](theirs, "heartbeat", dict(BEAT, queued=1, dropped=2))
    mine = await shown()
    assert mine[str(agent)] == (3, 40) and str(theirs) not in mine
    assert mine[str(s["second"])][1] in (0, None)
    assert await shown(s["theirs"]["tenant"]) == {str(theirs): (1, 2)}
