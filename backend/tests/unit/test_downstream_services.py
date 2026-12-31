from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers import vpn_targets as api
from app.services import vpn_targets as wg


def sample():
    config = SimpleNamespace(subnet="10.10.8.0/24", tenant_id=uuid4(), is_enabled=True)
    peer = SimpleNamespace(
        id=uuid4(), device_id=uuid4(), assigned_ip="10.10.8.2/24", is_enabled=True
    )
    row = dict(
        id=uuid4(),
        device_id=None,
        alias="10.10.8.254",
        address="192.168.12.7",
        services=["snmp"],
        managed=True,
    )
    return config, peer, row


def test_scoped_service_selection():
    config, _, row = sample()
    manual = wg.plan(config, row, ["ssh", "winbox"])
    assert manual["source"] == "10.10.8.1"
    assert len(manual["apply"]) == 8
    for line in manual["apply"][2:]:
        assert "src-address=10.10.8.1 " in line
        assert "dst-port=8291 " in line or "dst-port=22 " in line
        assert "in-interface=wg-portal" in line or "chain=srcnat " in line
        if "chain=srcnat " in line:
            assert "connection-nat-state" not in line
    assert all(str(row["id"]) in cmd for cmd in manual["apply"])
    assert not any("8728" in cmd for cmd in wg.plan(config, row, wg.SERVICES)["apply"])
    with pytest.raises(ValidationError):
        api.Selection(services=["ssh;quit"])
    with pytest.raises(ValidationError):
        api.Selection(services=[])
    with pytest.raises(ValueError):
        wg.plan(config, dict(row, alias="10.10.9.254"), ["ping"])


async def test_failed_rule_change_restores_old_selection(monkeypatch):
    config, peer, row = sample()
    db = AsyncMock()

    @asynccontextmanager
    async def connect(*args):
        yield object(), "fixture"

    monkeypatch.setattr(wg, "pinned_ssh", connect)
    monkeypatch.setattr(wg, "execute", AsyncMock(return_value="1"))
    install = AsyncMock(side_effect=[ValueError("failure"), None])
    monkeypatch.setattr(wg, "install", install)
    with pytest.raises(HTTPException, match="restored"):
        await wg.deploy(db, config, peer, row, ["ssh"])
    assert install.await_args.args[2] == wg.plan(config, row, ["snmp"])["apply"]
    db.execute.assert_not_called()
    install.side_effect = [ValueError(), ValueError()]
    with pytest.raises(HTTPException, match="rollback"):
        await wg.deploy(db, config, peer, row, ["ssh"])


async def test_snmp_v3_profile_never_leaves_the_server(monkeypatch):
    config, peer, row = sample()
    monkeypatch.setattr(api, "locked_target", AsyncMock(return_value=row))
    credentials = {
        "snmp_version": "v3",
        "security_level": "authPriv",
        "auth_passphrase": "fixture-only",
    }
    monkeypatch.setattr(api, "snmp_credentials", AsyncMock(return_value=credentials))
    discover = AsyncMock(return_value={"sys_object_id": "1.3.6", "sys_name": "Printer"})
    monkeypatch.setattr(api.snmp_proxy, "snmp_discover", discover)
    result = await api.probe(row["id"], api.Probe(profile_id=uuid4()), (config, peer), AsyncMock())
    discover.assert_awaited_once_with(row["alias"], **credentials)
    assert result["can_enroll"] and "fixture-only" not in str(result)
    assert "ping" not in result


async def test_no_login_claim_for_unenrolled_tcp(monkeypatch):
    config, peer, row = sample()
    row["services"] = ["ssh", "winbox", "routeros"]
    monkeypatch.setattr(api, "locked_target", AsyncMock(return_value=row))
    monkeypatch.setattr(wg.asyncio, "open_connection", AsyncMock(side_effect=TimeoutError()))
    result = await api.probe(row["id"], api.Probe(), (config, peer), AsyncMock())
    assert list(result["checks"].values()) == ["No TCP connection"] * 3
    assert not result["can_enroll"]


async def test_cleanup_requires_human_and_removes_owned_rules(monkeypatch):
    config, peer, row = sample()
    db = AsyncMock()
    from unittest.mock import MagicMock

    row["peer_id"] = peer.id
    result = MagicMock()
    result.mappings.return_value.first.return_value = row
    db.execute.return_value = result
    db.scalar.return_value = peer
    monkeypatch.setattr(wg.vpn_service, "get_vpn_config", AsyncMock(return_value=config))
    deploy = AsyncMock()
    monkeypatch.setattr(wg, "deploy", deploy)
    did = uuid4()
    with pytest.raises(HTTPException):
        await wg.cleanup_device(db, config.tenant_id, did, SimpleNamespace(is_api_key=True))
    deploy.assert_not_awaited()
    await wg.cleanup_device(db, config.tenant_id, did, SimpleNamespace(is_api_key=False))
    deploy.assert_awaited_once_with(db, config, peer, row, [])


@pytest.mark.parametrize("service,ports", [("logs", "514,162"), ("flows", "2055,6343")])
def test_reverse_rules_scoped_to_alias(service, ports, monkeypatch):
    from ipaddress import IPv4Network

    config, _, row = sample()
    row["address"] = "192.0.2.4"
    monkeypatch.setattr(wg, "PRIVATE", (IPv4Network("192.0.2.0/24"),))
    rules = wg.plan(config, row, [service])
    forward, nat = rules["apply"][2:]
    for line in (forward, nat):
        assert f"src-address={row['address']} " in line
        assert f"dst-address={rules['source']} " in line
        assert f"protocol=udp dst-port={ports} " in line
        assert "out-interface=wg-portal " in line
        assert str(row["id"]) in line
        assert "masquerade" not in line and "dstnat" not in line
    assert "chain=forward " in forward and "action=accept " in forward
    assert "chain=srcnat " in nat and f"action=src-nat to-addresses={row['alias']} " in nat
    assert not any(
        "514,162" in line or "2055,6343" in line
        for line in wg.commands(config.subnet, row["alias"], row["address"])["apply"]
    )


async def test_reverse_services_require_opt_in(monkeypatch):
    config, peer, row = sample()
    monkeypatch.setattr(api, "locked_target", AsyncMock(return_value=row))
    monkeypatch.setattr(api.settings, "TOD_COLLECTOR", False)
    data = api.Selection(services=["logs", "flows"])
    with pytest.raises(HTTPException) as denied:
        await api.preview(row["id"], data, (config, peer), AsyncMock())
    assert denied.value.status_code == 409
    change = AsyncMock()
    monkeypatch.setattr(api, "deploy", change)
    with pytest.raises(HTTPException) as denied:
        await api.rules(
            row["id"], "apply", data, SimpleNamespace(user_id=uuid4()), (config, peer), AsyncMock()
        )
    assert denied.value.status_code == 409
    change.assert_not_awaited()
    monkeypatch.setattr(api.settings, "TOD_COLLECTOR", True)
    plan = await api.preview(row["id"], data, (config, peer), AsyncMock())
    assert len(plan["apply"]) == 6


async def test_reverse_mixed_rule_counts(monkeypatch):
    config, _, row = sample()
    services = ["ping", "logs", "flows"]
    rules = wg.plan(config, row, services)
    execute = AsyncMock(side_effect=[""] * len(rules["apply"]) + ["3", "4"])
    monkeypatch.setattr(wg, "execute", execute)
    await wg.install(object(), row, rules["apply"], services)
    assert execute.await_count == len(rules["apply"]) + 2
    execute.side_effect = [""] * len(rules["apply"]) + ["3", "3"]
    with pytest.raises(ValueError, match="count mismatch"):
        await wg.install(object(), row, rules["apply"], services)


async def test_reverse_removal_clears_telemetry_selection(monkeypatch):
    config, peer, row = sample()
    row["services"] = ["logs", "flows", "snmp"]
    db = AsyncMock()

    @asynccontextmanager
    async def connect(*args):
        yield object(), "fixture"

    monkeypatch.setattr(wg, "pinned_ssh", connect)
    monkeypatch.setattr(wg, "execute", AsyncMock(return_value="1"))
    monkeypatch.setattr(wg, "install", AsyncMock())
    await wg.deploy(db, config, peer, row, [])
    assert db.execute.await_args.args[1]["s"] == ["snmp"]
