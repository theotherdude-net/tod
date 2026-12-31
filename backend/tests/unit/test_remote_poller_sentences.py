"""The two sentences the server writes about a remote poller, as a person reads them."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

from app.routers import agents, checks

TENANT = UUID(int=1)
POLLER = UUID(int=2)
DEVICES = {str(UUID(int=10)): "192.0.2.10", str(UUID(int=11)): "192.0.2.11"}


def session(rows=()):
    db = MagicMock()
    db.execute = AsyncMock(return_value=SimpleNamespace(all=lambda: list(rows)))

    @asynccontextmanager
    async def begin():
        yield db

    return SimpleNamespace(begin=begin)


async def test_a_silent_remote_poller_is_named_in_the_alert_with_what_it_affects(monkeypatch):
    silent = SimpleNamespace(id=POLLER, tenant_id=TENANT, label="Branch office", targets=DEVICES)
    monkeypatch.setattr(agents, "AdminAsyncSessionLocal", session([silent]))
    monkeypatch.setattr(agents, "AsyncSessionLocal", session())
    monkeypatch.setattr(agents, "set_tenant_context", AsyncMock())
    monkeypatch.setattr(agents, "approved", AsyncMock(return_value=DEVICES))
    raised = AsyncMock()
    monkeypatch.setattr(agents, "transition", raised)
    await agents.check_outages()
    raised.assert_awaited_once()
    _, poller, device, key, bad, message = raised.await_args.args
    assert (poller, device, key, bad) == (silent, UUID(int=10), "offline", True)
    assert (
        message == "Remote poller Branch office missed three heartbeats. 2 device checks affected."
    )


async def test_a_result_from_a_place_that_no_longer_exists_is_named_plainly(monkeypatch):
    gone = UUID(int=3)
    check = dict(id=UUID(int=20), name="mail", enabled=True)
    seen = dict(state="fail", at=datetime(2026, 3, 1, tzinfo=UTC), latency_ms=None, failures=2)
    answers = iter([[check], [], []])
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=lambda *_: SimpleNamespace(mappings=lambda rows=next(answers): rows)
    )
    monkeypatch.setattr(checks, "_check_tenant_access", AsyncMock())
    monkeypatch.setattr(checks, "_agents", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        checks,
        "verdict",
        lambda *_: dict(
            state="failing",
            since=seen["at"],
            failing={"server", gone},
            passing=set(),
            silent=set(),
            by_vantage={"server": seen, gone: seen},
        ),
    )
    listed = await checks.list_checks(TENANT, user=MagicMock(), db=db)
    places = listed["items"][0]["verdict"]["places"]
    assert [(p["id"], p["name"]) for p in places] == [
        (None, "TOD server"),
        (gone, "A removed remote poller"),
    ]
