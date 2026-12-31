"""A check that names a device raises an alert on it when enough places say it is failing."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import alert_evaluator, check_results, maintenance

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
REAL_DISPATCH = alert_evaluator._dispatch_async


@pytest_asyncio.fixture
async def watch(admin_session, service_engine, create_test_tenant, create_test_device, monkeypatch):  # fmt: skip
    db = admin_session
    # Alerts are written by the service role in production. A superuser would hide a missing grant.
    as_service = async_sessionmaker(service_engine, class_=AsyncSession, expire_on_commit=False)
    for module in (alert_evaluator, maintenance):
        monkeypatch.setattr(module, "AdminAsyncSessionLocal", as_service)
    sent = AsyncMock()
    monkeypatch.setattr("app.services.notification_service.dispatch_notifications", sent)
    monkeypatch.setattr(alert_evaluator, "publish_event", AsyncMock())
    channel = {"id": "c1", "channel_type": "webhook"}
    monkeypatch.setattr(alert_evaluator, "_get_channels_for_tenant", AsyncMock(return_value=[channel]))  # fmt: skip
    monkeypatch.setattr(alert_evaluator, "_dispatch_async", REAL_DISPATCH)
    s = dict(db=db, sent=sent)
    for who in ("a", "b"):
        tenant = await create_test_tenant(db)
        device = await create_test_device(db, tenant.id, ip_address="192.0.2.31")
        agent = await db.scalar(
            text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,digest)
                VALUES(:t,'agent',60,:digest) RETURNING id"""),
            dict(t=tenant.id, digest=(str(tenant.id) * 2).replace("-", "")[:64]),
        )
        s[who] = dict(tenant=tenant.id, device=device.id, agent=agent)
        for name, on, places in (("named", device.id, 2), ("one", device.id, 1), ("loose", None, 1)):  # fmt: skip
            s[who][name] = await db.scalar(
                text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents,device_id,
                        failing_after,min_vantages)
                    VALUES(:t,:name,'ping','192.0.2.1',true,:agents,:device,2,:places)
                    RETURNING id"""),
                dict(t=tenant.id, name=name, agents=[agent], device=on, places=places),
            )
    await db.commit()
    # Every result gets its own moment, later than the one before and inside the fresh window.
    start, told = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=170), []

    async def said(who, place, check, *states):
        """What the place reports next, oldest first."""
        rows = []
        for state in states:
            told.append(state)
            at = (start + timedelta(seconds=2 * len(told))).isoformat()
            rows.append(dict(check_id=str(s[who][check]), at=at, state=state, detail={}))
        async with as_service() as service:
            assert await service.scalar(text("SELECT current_user")) == "tod_service"
            vantage = s[who]["agent"] if place == "agent" else None
            await check_results.store(service, s[who]["tenant"], vantage, rows)
            await service.commit()
        await asyncio.sleep(0.1)

    async def alerts(who):
        found = await db.execute(
            text("""SELECT device_id,metric,status,severity FROM alert_events
                WHERE tenant_id=:t ORDER BY fired_at,status"""),
            dict(t=s[who]["tenant"]),
        )
        await db.rollback()
        return [tuple(r) for r in found]

    s.update(said=said, alerts=alerts)
    yield s
    for who in ("a", "b"):
        await db.execute(text("DELETE FROM tenants WHERE id=:id"), dict(id=s[who]["tenant"]))
    await db.commit()


async def test_enough_failing_places_open_one_alert_and_passing_closes_it(watch):
    s, a = watch, watch["a"]
    metric = f"check:{a['named']}"
    # One place failing is short of the two the check asks for.
    await s["said"]("a", "server", "named", "fail", "fail")
    assert await s["alerts"]("a") == []
    await s["said"]("a", "agent", "named", "fail", "fail")
    assert await s["alerts"]("a") == [(a["device"], metric, "firing", "warning")]
    assert s["sent"].await_count == 1
    assert "named" in s["sent"].await_args.args[0]["message"]
    # More failures say nothing new.
    await s["said"]("a", "agent", "named", "fail")
    assert len(await s["alerts"]("a")) == 1 and s["sent"].await_count == 1
    # One place recovering is not the target passing everywhere it is watched from: "partial".
    await s["said"]("a", "agent", "named", "ok")
    assert [row[2] for row in await s["alerts"]("a")] == ["firing"]
    await s["said"]("a", "server", "named", "ok")
    assert sorted(row[2] for row in await s["alerts"]("a")) == ["resolved", "resolved"]
    assert s["sent"].await_count == 2
    # Nothing was written for the other organization.
    assert await s["alerts"]("b") == []


async def test_a_place_that_could_not_run_the_check_never_makes_a_failure(watch):
    s = watch
    await s["said"]("a", "server", "one", "error", "error", "unsupported")
    await s["said"]("a", "agent", "one", "fail")
    assert await s["alerts"]("a") == []
    assert s["sent"].await_count == 0


async def test_a_check_that_names_no_device_raises_no_alert(watch):
    s = watch
    await s["said"]("a", "server", "loose", "fail", "fail")
    assert await s["alerts"]("a") == []


async def test_maintenance_holds_the_notification(watch):
    s, a = watch, watch["a"]
    await s["db"].execute(
        text("""INSERT INTO maintenance_windows(tenant_id,name,device_ids,start_at,end_at)
            VALUES(:t,'fixture',CAST(:d AS jsonb),now() - interval '1 hour',now() + interval '1 hour')"""),
        dict(t=a["tenant"], d=json.dumps([str(a["device"])])),
    )
    await s["db"].commit()
    await s["said"]("a", "server", "one", "fail", "fail")
    # The alert is recorded, and nothing is sent while the window is open.
    assert [row[1:3] for row in await s["alerts"]("a")] == [(f"check:{a['one']}", "firing")]
    assert s["sent"].await_count == 0


async def test_two_places_reporting_together_open_one_alert(watch, service_engine):
    """Each would find no open alert without the lock they are judged under.

    This cannot be made to fail on demand: without the lock it fails only when the two overlap.
    """
    s, a = watch, watch["a"]
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=100)

    async def place(vantage, offset):
        rows = [
            dict(
                check_id=str(a["one"]),
                at=(start + timedelta(seconds=offset + 2 * i)).isoformat(),
                state="fail",
                detail={},
            )
            for i in range(2)
        ]
        async with AsyncSession(service_engine) as service:
            await check_results.store(service, a["tenant"], vantage, rows)
            await service.commit()

    await asyncio.gather(place(None, 0), place(a["agent"], 1))
    await asyncio.sleep(0.1)
    assert [row[2] for row in await s["alerts"]("a")] == ["firing"]
    assert s["sent"].await_count == 1
