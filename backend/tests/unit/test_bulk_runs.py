from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import bulk as routes
from app.services import bulk
from app.services.template_service import export_difference


def test_nested_paths_cycles_and_unmapped_parent():
    def row(i, parent=None, gateway=None):
        return SimpleNamespace(id=i, hostname=str(i), gateway=gateway, upstream_id=parent)

    graph = [row(1, 3), row(2, 1, 1), row(3, 2), row(4, 5)]
    result = bulk.dependencies(graph, [1, 4])
    assert len(result) == 1
    assert [d["name"] for d in result[0]["affected"]] == ["2", "3"]
    assert bulk.dependencies(graph, [1]) == result


def test_bounded_impact_and_hidden_changes():
    rows = [
        SimpleNamespace(id=i, hostname=str(i), gateway=0, upstream_id=None) for i in range(1000)
    ]
    impact = bulk.dependencies(rows, [0])[0]
    assert impact["count"] == 999 and len(impact["affected"]) == 50
    rows[-1].id = 1000
    assert bulk.dependencies(rows, [0])[0] != impact


def test_export_diff():
    assert export_difference(
        "# time 1\n/ip dns\nset servers=a", "# time 2\n/ip dns\nset servers=b"
    ).endswith("-set servers=a\n+set servers=b")
    assert export_difference("# one\n/ip dns", "# two\n/ip dns").startswith("No differences")
    with pytest.raises(ValueError):
        export_difference("/ip dns", "")


@pytest.mark.asyncio
async def test_owner_and_command_guards():
    with pytest.raises(HTTPException):
        await routes.owner(
            uuid4(), SimpleNamespace(is_super_admin=False, tenant_id=uuid4()), AsyncMock()
        )
    with pytest.raises(HTTPException):
        bulk.validate(dict(command="/system reboot"))
    with pytest.raises(HTTPException):
        bulk.validate(dict(path="/ip/dns", properties={"password": "hidden"}))


@pytest.mark.asyncio
@pytest.mark.parametrize("changed,expected", [(True, "drift"), (False, "verified")])
async def test_dns_read_check_write_read(monkeypatch, changed, expected):
    def result(value):
        return {"success": True, "data": [{"servers": value}]}

    plan = dict(path="/ip/dns", properties=dict(servers="new"))
    read = AsyncMock(
        side_effect=[result("old"), result("other" if changed else "old"), result("new")]
    )
    write = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(bulk.proxy, "browse_menu", read)
    monkeypatch.setattr(bulk.proxy, "update_entry", write)
    _, prior = await bulk.perform("fixture", plan, "preview", {})
    write.assert_not_awaited()
    status, data = await bulk.perform("fixture", plan, "queued", prior)
    assert status == expected and data["before"] == dict(servers="old")
    if changed:
        write.assert_not_awaited()
    else:
        write.assert_awaited_once()
        assert data["after"] == plan["properties"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "before,after,expected",
    [(0, 1, "verified"), (1, 1, "unchanged"), (0, 0, "unverified"), (0, 2, "unverified")],
)
async def test_add_verification(monkeypatch, before, after, expected):
    plan = dict(path="/interface/vlan", properties=dict(name="fixture"))
    read = AsyncMock(
        side_effect=[
            dict(success=True, data=[plan["properties"]] * n) for n in [before, before, after]
        ]
    )
    write = AsyncMock(return_value=dict(success=True))
    monkeypatch.setattr(bulk.proxy, "browse_menu", read)
    monkeypatch.setattr(bulk.proxy, "add_entry", write)
    _, prior = await bulk.perform("fixture", plan, "preview", {})
    assert (await bulk.perform("fixture", plan, "queued", prior))[0] == expected
    assert write.await_count == int(not before)


@pytest.mark.asyncio
async def test_unknown_does_not_retry(monkeypatch):
    cli = AsyncMock(return_value=dict(success=False))
    monkeypatch.setattr(bulk.proxy, "execute_cli", cli)
    assert await bulk.perform("fixture", dict(command="/system/resource/print"), "queued", {}) == (
        "unknown",
        {},
    )
    cli.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_refusal_keeps_the_routers_reason(monkeypatch):
    cli = AsyncMock(return_value=dict(success=False, error="no such command " + "x" * 900))
    monkeypatch.setattr(bulk.proxy, "execute_cli", cli)
    status, evidence = await bulk.perform("fixture", dict(command="/nope"), "queued", {})
    assert status == "unknown"
    assert evidence["error"].startswith("no such command") and len(evidence["error"]) == 500
