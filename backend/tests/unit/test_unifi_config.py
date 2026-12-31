from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from app.integrations import unifi_config as cfg


@pytest.mark.asyncio
async def test_rename_preserves_settings_and_checks_revision(monkeypatch):
    uid = uuid4()
    original = dict(
        id=str(uid),
        name="old",
        management="GATEWAY",
        vlanId=7,
        enabled=True,
        ipv4Configuration={"prefixLength": 24},
        default=False,
        metadata={"origin": "USER_DEFINED"},
    )
    mock = AsyncMock(side_effect=[original, original, {}, dict(original, name="new")])
    monkeypatch.setattr(cfg, "site_request", mock)
    with pytest.raises(HTTPException) as error:
        await cfg.rename(None, uid, "new", "expired")
    assert error.value.status_code == 409
    assert mock.await_count == 1
    await cfg.rename(None, uid, "new", cfg.revision(original))
    assert mock.await_args_list[2].kwargs["network_update"] == dict(
        name="new",
        management="GATEWAY",
        vlanId=7,
        enabled=True,
        ipv4Configuration={"prefixLength": 24},
    )
    for change in (
        dict(default=True),
        dict(extra=1),
        dict(metadata={}),
        dict(metadata={"origin": "USER_DEFINED", "configurable": False}),
    ):
        assert not cfg.editable({**original, **change})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,record,field,value",
    [
        (
            "networks",
            dict(
                name="old",
                enabled=True,
                management="GATEWAY",
                default=False,
                vlanId=4,
                ipv4Configuration={
                    "dhcpConfiguration": {"leaseTimeSeconds": 300, "mode": "SERVER"}
                },
            ),
            "ipv4Configuration.dhcpConfiguration.leaseTimeSeconds",
            600,
        ),
        (
            "wifi",
            dict(
                type="STANDARD",
                name="ap",
                enabled=True,
                network={},
                securityConfiguration={"type": "WPA2_PERSONAL", "passphrase": "fixture-only"},
                hideName=False,
                clientIsolationEnabled=False,
                uapsdEnabled=False,
                multicastToUnicastConversionEnabled=False,
                channel2gLockedTo6=False,
                dtimPeriod2gLockedTo3=False,
            ),
            "hideName",
            True,
        ),
        (
            "dns",
            dict(type="A_RECORD", domain="example.org", enabled=True, ipv4Address="192.0.2.4"),
            "ipv4Address",
            "192.0.2.5",
        ),
        (
            "firewall",
            dict(
                name="policy",
                enabled=True,
                index=5,
                loggingEnabled=False,
                source={},
                destination={},
                action={},
                ipProtocolScope={},
            ),
            "loggingEnabled",
            True,
        ),
        ("zones", dict(name="group", networkIds=[]), "name", "new"),
        ("lists", dict(name="ports", type="PORTS", items=[]), "name", "new"),
        (
            "acl",
            dict(name="acl", type="IP", index=1, action="BLOCK", enabled=True),
            "enabled",
            False,
        ),
    ],
)
async def test_site_updates(monkeypatch, kind, record, field, value):
    uid = uuid4()
    d = dict(id=str(uid), metadata={"origin": "USER_DEFINED"}, **record)
    rev = cfg.token(kind, d)
    assert not cfg.can_edit(kind, {**d, "metadata": {"origin": "SYSTEM_DEFINED"}})
    assert not cfg.can_edit(kind, {**d, "unknown": 1})
    assert "passphrase" not in str(cfg.controls(kind, d))
    if kind == "wifi":
        assert not cfg.can_edit(
            kind,
            {**d, "securityConfiguration": {"type": "WPA2_PERSONAL", "passphrase": "********"}},
        )

    async def send(adapter, path, **kwargs):
        assert path == cfg.PATHS[kind] + "/" + str(uid)
        if kwargs:
            body = kwargs["network_update"]
            assert not {"id", "metadata", "default"} & body.keys()
            if kind == "wifi":
                assert body["securityConfiguration"] == record["securityConfiguration"]
            d.update(body)
        return d

    monkeypatch.setattr(cfg, "site_request", send)
    for patch, token in [
        ({"securityConfiguration.passphrase": "never"}, rev),
        ({field: value}, "bad"),
        ({field: []}, rev),
    ]:
        with pytest.raises(HTTPException):
            await cfg.apply_changes(None, kind, uid, patch, token)
    await cfg.apply_changes(None, kind, uid, {field: value}, rev)
    assert cfg.controls(kind, d)[field] == value
