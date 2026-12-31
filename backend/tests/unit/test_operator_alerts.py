from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.routers import alerts


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metric,op,threshold,first,second",
    [
        (
            "cpu_load",
            "gte",
            0,
            {"recent": True, "last_cpu_load": 0, "last_memory_used_pct": None},
            {"recent": False},
        ),
        ("temperature", "gt", 40, {"temperature": 41, "recent": False}, {"recent": False}),
        (
            "signal_strength",
            "lt",
            -75,
            {"radios": [{"avg_signal": -42}, {"avg_signal": -80}]},
            {"radios": []},
        ),
        (
            "client_count",
            "gt",
            4,
            {"radios": [{"client_count": 2}, {"client_count": 3}]},
            {"radios": []},
        ),
    ],
)
async def test_preview_uses_available_readings_only(
    monkeypatch, metric, op, threshold, first, second
):
    monkeypatch.setattr(alerts, "_check_tenant_access", AsyncMock())
    db = AsyncMock()
    rows = MagicMock()
    rows.mappings.return_value = [dict(hostname="one", **first), dict(hostname="two", **second)]
    db.execute.return_value = rows
    tenant, group = uuid4(), uuid4()
    data = await alerts.preview_rule(tenant, metric, op, threshold, group_id=group, db=db)
    assert data == {"sampled": 1, "total": 2, "matches": 1, "examples": ["one"]}
    assert db.execute.await_args.args[1] == {
        "tenant": tenant,
        "group_id": group,
        "device": None,
        "site_id": None,
        "tag_id": None,
    }
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["site", "tag"])
async def test_dynamic_target_membership(monkeypatch, scope):
    from app.services import alert_evaluator as ev

    rule = dict(
        id="rule",
        metric="cpu_load",
        device_id=None,
        group_id=None,
        operator="gt",
        threshold=50,
        duration_polls=2,
    )
    rule[scope + "_id"] = "test"
    monkeypatch.setattr(ev, "_is_device_in_maintenance", AsyncMock(return_value=False))
    monkeypatch.setattr(ev, "_get_rules_for_tenant", AsyncMock(return_value=[rule]))
    monkeypatch.setattr(ev, "_get_redis", AsyncMock())
    increment = AsyncMock(return_value=False)
    monkeypatch.setattr(ev, "_increment_breach", increment)
    for memberships in [[], ["site:other", "tag:other"], [scope + ":test"]]:
        monkeypatch.setattr(
            ev, "_get_device_alert_state", AsyncMock(return_value=(memberships, set(), set()))
        )
        await ev.evaluate("d", "tenant", "integration", {"cpu_percent": 93})
    increment.assert_awaited_once()


@pytest.mark.asyncio
async def test_scope_denies_foreign_and_ambiguous_targets():
    from fastapi import HTTPException

    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute.return_value = result
    tenant = uuid4()
    target = alerts.AlertRuleCreate(
        name="cpu", metric="cpu_load", operator="gt", threshold=80, site_id=str(uuid4())
    )
    with pytest.raises(HTTPException) as exc:
        await alerts._require_tenant_targets(db, tenant, target)
    assert exc.value.status_code == 404
    assert db.execute.await_args.args[1]["tenant"] == tenant
    target.tag_id = str(uuid4())
    with pytest.raises(HTTPException) as exc:
        await alerts._require_tenant_targets(db, tenant, target)
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_peaks_optional_and_zero_distinct_from_missing():
    from app.routers.metrics import _add_peaks

    db = AsyncMock()
    devices = [{"id": uuid4()} for _ in range(14)]
    db.execute.return_value = [(devices[0]["id"], 0), (devices[-1]["id"], 987)]
    await _add_peaks(db, devices, None)
    db.execute.assert_not_awaited()
    await _add_peaks(db, devices, "1h")
    db.execute.assert_awaited_once()
    assert devices[0]["peak_bps"] == 0
    assert devices[1]["peak_bps"] is None
    assert devices[-1]["peak_bps"] == 987
