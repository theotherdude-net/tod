"""A rule that hovers and then stays breaching, against the real alert rows."""

import asyncio
import json
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.services import alert_evaluator

from .test_link_health import ether, link  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def rows(s, device=None):
    found = await s["db"].execute(
        text("""SELECT status,is_flapping,resolved_at IS NULL FROM alert_events
            WHERE device_id=:d ORDER BY fired_at,id"""),
        dict(d=(device or s["device"]).id),
    )
    await s["db"].commit()
    return [tuple(r) for r in found]


def unresolved(found):
    return [status for status, _, still in found if still]


async def aged(s, minutes):
    """Move the open flapping alert back in time, as if it had opened that long ago."""
    await s["db"].execute(
        text("""UPDATE alert_events SET fired_at=now() - make_interval(mins => :m)
            WHERE status='flapping' AND resolved_at IS NULL"""),
        dict(m=minutes),
    )
    await s["db"].commit()


@pytest.fixture
def channel(link, monkeypatch):  # noqa: F811
    # An operator linked a channel. Sending is recorded instead of done.
    monkeypatch.setattr(
        alert_evaluator,
        "_get_channels_for_rule",
        AsyncMock(return_value=[{"id": str(uuid.uuid4()), "channel_type": "webhook"}]),
    )

    async def sent():
        await asyncio.sleep(0.05)
        return [call.args[0]["status"] for call in link["dispatched"].call_args_list]

    return dict(link, sent=sent)


async def test_a_reading_that_hovers_then_stays_over_is_one_alert_and_is_sent_once(channel):
    s = channel
    await s["rule"]("cpu_load", "gt", 90)

    async def poll(cpu, times=1):
        for _ in range(times):
            await alert_evaluator.evaluate(
                str(s["device"].id),
                str(s["owner"].id),
                "health",
                {"health": {"cpu_load": str(cpu)}},
            )

    for cpu in (95, 10, 95, 10):
        await poll(cpu)
    assert await s["sent"]() == ["firing", "resolved", "firing", "resolved"]
    # The fifth change in ten minutes is stored as flapping and not sent.
    await poll(95)
    assert unresolved(await rows(s)) == ["flapping"]
    # Staying over the limit adds no rows.
    await poll(95, times=6)
    found = await rows(s)
    assert len(found) == 5 and unresolved(found) == ["flapping"]
    assert len(await s["sent"]()) == 4
    # Nine minutes after it opened it is still inside the window.
    await aged(s, 9)
    await poll(95)
    assert unresolved(await rows(s)) == ["flapping"] and len(await s["sent"]()) == 4
    # Past the window, in a maintenance window: held, as any other alert would be.
    await aged(s, 11)
    await s["db"].execute(
        text("""INSERT INTO maintenance_windows(tenant_id,name,device_ids,start_at,end_at)
            VALUES(:t,'fixture',CAST(:d AS jsonb),now() - interval '1 hour',now() + interval '1 hour')"""),
        dict(t=s["owner"].id, d=json.dumps([str(s["device"].id)])),
    )
    await s["db"].commit()
    await poll(95)
    assert unresolved(await rows(s)) == ["flapping"] and len(await s["sent"]()) == 4
    await s["db"].execute(text("DELETE FROM maintenance_windows"))
    await s["db"].commit()
    # Past the window and still over: it becomes a firing alert and is sent once.
    await poll(95, times=3)
    found = await rows(s)
    assert len(found) == 5 and unresolved(found) == ["firing"]
    assert (await s["sent"]())[4:] == ["firing"]
    # Recovery resolves that one alert and leaves nothing open.
    await poll(10)
    assert unresolved(await rows(s)) == []


async def test_a_link_that_flaps_and_then_stays_bad_is_one_alert_and_one_notification(channel):
    s = channel
    await s["rule"]("link_flapping", "gte", 3)
    downs = 0

    async def window(flaps):
        """Replace the last minutes of readings: `flaps` link-downs, or none."""
        nonlocal downs
        await s["emptied"]()
        for i in range(4):
            await s["polled"](4 - i, [ether(link_downs=downs)])
            if i < flaps:
                downs += 1
        await s["polled"](0, [ether(link_downs=downs)])
        await s["evaluate"]()

    # The link flaps, settles, flaps, settles: two alerts opened and resolved, each sent.
    for flaps in (3, 0, 3, 0):
        await window(flaps)
    assert await s["sent"]() == ["firing", "resolved", "firing", "resolved"]
    # It flaps again and this time keeps flapping.
    for _ in range(4):
        await window(3)
    found = await rows(s)
    assert unresolved(found) == ["flapping"] and len(found) == 5
    assert len(await s["sent"]()) == 4
    await aged(s, 11)
    for _ in range(3):
        await window(3)
    found = await rows(s)
    assert unresolved(found) == ["firing"] and len(found) == 5
    assert (await s["sent"]())[4:] == ["firing"]
