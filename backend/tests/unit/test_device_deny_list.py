"""An operator deny list that cannot be read refuses every address, clearly, without a server error."""

import asyncio
import ipaddress
import logging

import pytest
from fastapi import HTTPException

from app.services import device

SETTING = "TOD_DEVICE_DENY_CIDRS"
# Outside the tunnel range, so no database is consulted.
ADDRESSES = ("198.51.100.7/32", "203.0.113.0/24", "2001:db8::7/128")


def check(network):
    return asyncio.run(
        device.require_allowed_network(None, None, ipaddress.ip_network(network, strict=False))
    )


@pytest.mark.parametrize(
    "value", ["not-a-network", "192.0.2.0/24,172.30.250.0/33", "192.0.2.0/24;198.51.100.0/24"]
)
def test_unreadable_list_refuses_every_address_with_a_message(monkeypatch, caplog, value):
    monkeypatch.setenv(SETTING, value)
    caplog.set_level(logging.ERROR, logger="app.services.device")
    for _ in range(2):
        for network in ADDRESSES:
            with pytest.raises(HTTPException) as refused:
                check(network)
            assert refused.value.status_code == 503
            assert refused.value.detail == (
                "Addresses cannot be checked: the operator's list of reserved networks is not valid."
            )
    # One line for the operator, naming the setting and the entry. Not one per request.
    lines = [r.getMessage() for r in caplog.records if r.name == "app.services.device"]
    assert len(lines) == 1, lines
    assert SETTING in lines[0] and "refused" in lines[0]


def test_readable_list_still_reserves_only_its_networks(monkeypatch, caplog):
    monkeypatch.setenv(SETTING, " 192.0.2.0/24 , 2001:db8:1::/48,,198.51.100.9/24")
    caplog.set_level(logging.ERROR, logger="app.services.device")
    for network in ("192.0.2.5/32", "2001:db8:1::5/128", "198.51.100.200/32"):
        with pytest.raises(HTTPException) as refused:
            check(network)
        assert refused.value.status_code == 403
    for network in ("203.0.113.5/32", "2001:db8:2::5/128"):
        assert check(network) is None
    monkeypatch.delenv(SETTING)
    assert check("192.0.2.5/32") is None
    assert not caplog.records


def test_an_unroutable_address_is_refused_as_before_when_the_list_is_unreadable(monkeypatch):
    monkeypatch.setenv(SETTING, "not-a-network")
    with pytest.raises(HTTPException) as refused:
        check("127.0.0.1/32")
    assert refused.value.status_code == 422
