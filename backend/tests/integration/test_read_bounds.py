"""The most one request for flows or events can take: rows returned and time in the database."""

import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from .test_flows_api import top  # noqa: F401
from .test_telemetry_events_api import INSERT, logs  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def _held_up(engine, table, request):
    """The reply to a request whose table another transaction keeps locked, and how long it took."""
    async with engine.connect() as holder:
        await holder.execute(text(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE"))
        began = time.monotonic()
        reply = await request()
        took = time.monotonic() - began
        await holder.rollback()
    return reply, took


async def test_flows_api_bounds(top, admin_engine):  # noqa: F811
    s = top
    # 100 sources, each larger than the next.
    for n in range(100):
        await s["add"](f"198.51.100.{n + 1}", "203.0.113.1", 10_000 - n)
    full = (await s["get"](limit=100)).json()
    # A page that is exactly full holds every group.
    assert [i["bytes"] for i in full["items"]] == [10_000 - n for n in range(100)]
    # One group more: the largest page stays at 100 and leaves out the smallest.
    await s["add"]("198.51.100.101", "203.0.113.1", 1)
    over = (await s["get"](limit=100)).json()
    assert over["items"] == full["items"]
    # What the page left out is still in the total, so the answer does not pass for all of it.
    assert over["coverage"]["total_bytes"] == sum(i["bytes"] for i in over["items"]) + 1
    for limit in (101, 1000, 0, -1):
        assert (await s["get"](limit=limit)).status_code == 422, limit
    assert len((await s["get"]()).json()["items"]) == 25

    # The query itself gives up after five seconds, whatever holds it.
    reply, took = await _held_up(admin_engine, "flow_minutes", s["get"])
    assert reply.status_code == 503 and reply.headers["Retry-After"] == "30"
    assert 4 < took < 10
    assert (await s["get"]()).status_code == 200


async def test_events_api_bounds(logs, admin_engine):  # noqa: F811
    s = logs

    async def add(count, first):
        for i in range(first, first + count):
            await s["db"].execute(
                INSERT,
                dict(
                    at=s["now"] - timedelta(seconds=i),
                    id=uuid.uuid4(),
                    tenant=s["owner"]["tenant_id"],
                    site=None,
                    device=s["device"].id,
                    source="syslog",
                    match="bound",
                    time_text=None,
                    severity=6,
                    facility=3,
                    program="p",
                    message=f"line {i}",
                    attributes="{}",
                ),  # fmt: skip
            )
        await s["db"].commit()

    await add(200, 0)
    full = (await s["get"](limit=200)).json()
    # A page that is exactly full holds every row and offers no further page.
    assert [i["message"] for i in full["items"]] == [f"line {i}" for i in range(200)]
    assert full["next"] is None
    # One row more: the largest page stays at 200, and the answer says there is more.
    await add(1, 200)
    over = (await s["get"](limit=200)).json()
    assert [i["id"] for i in over["items"]] == [i["id"] for i in full["items"]] and over["next"]
    rest = (await s["get"](limit=200, cursor=over["next"])).json()
    assert [i["message"] for i in rest["items"]] == ["line 200"] and rest["next"] is None
    for limit in (201, 5000, 0, -1):
        assert (await s["get"](limit=limit)).status_code == 422, limit

    # The query itself gives up after five seconds, whatever holds it.
    for params in ({}, {"text": "line"}):
        reply, took = await _held_up(
            admin_engine, "telemetry_events", lambda: s["get"](limit=10, **params)
        )
        assert reply.status_code == 503 and reply.headers["Retry-After"] == "30", params
        assert 4 < took < 10
    assert (await s["get"](limit=10)).status_code == 200
