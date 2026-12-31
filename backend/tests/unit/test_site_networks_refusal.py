"""An address inside a network allotted to another organization is refused where it is saved.

The decision cases are the ones the poller's check guard is tested with
(`poller/internal/synthetic/sites_test.go`), so the server refuses at save what the runner
would refuse at connect time. Documentation ranges stand for the site networks. Private
addresses appear only where the class of address is what is tested: an unreadable table
closes the private ranges. None of them is a network the team uses.
"""

import asyncio
import ipaddress
import json
import logging
import uuid

import pytest
from fastapi import HTTPException

from app.services import device

SETTING = "TOD_VPN_SITE_ROUTES"
A, B, OTHER = (uuid.UUID(int=n) for n in (0xA1, 0xB1, 0xC1))
TABLE = {
    str(A): ["198.51.100.0/24", "2001:db8:a::/48"],
    str(B): ["203.0.113.0/24", "198.51.100.128/25", "2001:db8:b::/48"],
}
RESERVED = (403, "Address is reserved by the TOD operator")
UNREADABLE = (
    503,
    "Addresses cannot be checked: the operator's table of site networks is not valid.",
)


def refused(tenant, address):
    try:
        asyncio.run(device.require_allowed_address(None, tenant, address))
    except HTTPException as e:
        return e.status_code, e.detail
    return None


@pytest.fixture(autouse=True)
def no_reserved_list(monkeypatch):
    monkeypatch.delenv("TOD_DEVICE_DENY_CIDRS", raising=False)
    monkeypatch.setattr(device, "_unreadable_site_table", None, raising=False)


@pytest.mark.parametrize(
    "tenant,address,expected",
    [
        (A, "198.51.100.5", None),
        (B, "198.51.100.5", RESERVED),
        (A, "203.0.113.5", RESERVED),
        # Allotted to both: nobody may use it.
        (A, "198.51.100.200", RESERVED),
        (B, "198.51.100.200", RESERVED),
        (A, "2001:db8:a::1", None),
        (B, "2001:db8:a::1", RESERVED),
        (A, "192.0.2.1", None),
        (B, "192.0.2.1", None),
        # An organization with no allotment of its own.
        (OTHER, "198.51.100.5", RESERVED),
        (OTHER, "192.0.2.1", None),
        # IPv4 carried in IPv6 is the IPv4 address.
        (B, "::ffff:198.51.100.5", RESERVED),
        (A, "::ffff:198.51.100.5", None),
    ],
)
def test_allotments(monkeypatch, tenant, address, expected):
    monkeypatch.setenv(SETTING, json.dumps(TABLE))
    assert refused(tenant, address) == expected


def test_refusal_does_not_say_whose_the_network_is(monkeypatch):
    monkeypatch.setenv(SETTING, json.dumps(TABLE))
    monkeypatch.setenv("TOD_DEVICE_DENY_CIDRS", "192.0.2.0/24")
    # The same answer as for a network the operator reserved for itself.
    assert refused(B, "198.51.100.5") == refused(B, "192.0.2.5") == RESERVED
    assert str(A) not in json.dumps(refused(B, "198.51.100.5"))


def test_a_label_that_is_no_organization_allots_to_nobody(monkeypatch):
    monkeypatch.setenv(SETTING, json.dumps({"some-label": ["198.51.100.0/24"]}))
    assert refused(A, "198.51.100.5") == RESERVED
    monkeypatch.setenv(SETTING, json.dumps({str(A).upper(): ["198.51.100.0/24"]}))
    assert refused(A, "198.51.100.5") == RESERVED


def test_a_network_is_refused_when_any_part_of_it_is_anothers(monkeypatch):
    monkeypatch.setenv(SETTING, json.dumps(TABLE))

    def scan(tenant, network):
        try:
            asyncio.run(device.require_allowed_network(None, tenant, ipaddress.ip_network(network)))
        except HTTPException as e:
            return e.status_code, e.detail
        return None

    assert scan(A, "198.51.100.0/26") is None
    assert scan(A, "198.51.100.0/24") == RESERVED
    assert scan(OTHER, "198.51.0.0/16") == RESERVED
    assert scan(OTHER, "192.0.2.128/25") is None


@pytest.mark.parametrize(
    "address,closed",
    [
        ("10.1.2.3", True),  # private, 10/8
        ("172.16.0.1", True),  # private, first of 172.16/12
        ("172.31.255.254", True),  # private, last of 172.16/12
        ("192.168.50.5", True),  # private, 192.168/16
        ("100.64.0.1", True),  # shared address space, 100.64/10
        ("fc00::1", True),  # unique local, fc00::/7
        ("fdff::1", True),  # unique local, last half
        ("::ffff:192.168.50.5", True),  # a private address written as mapped IPv6
        ("172.32.0.1", False),  # just past 172.16/12
        ("100.128.0.1", False),  # just past 100.64/10
        ("198.51.100.7", False),
        ("2001:db8::1", False),
    ],
)
def test_unreadable_table_closes_private_addresses_only(monkeypatch, caplog, address, closed):
    monkeypatch.setenv(SETTING, '{"%s": ["198.51.100.7/24"]}' % A)
    caplog.set_level(logging.ERROR, logger="app.services.device")
    assert refused(A, address) == (UNREADABLE if closed else None)
    assert refused(A, address) == (UNREADABLE if closed else None)
    # Said once in the log, however many addresses are refused.
    assert len([r for r in caplog.records if SETTING in r.getMessage()]) == (1 if closed else 0)


def test_an_organization_listed_twice_fails_closed_and_says_why(monkeypatch, caplog):
    from app.services.vpn_service import _approved_peer_routes

    monkeypatch.setenv(SETTING, '{"%s": ["198.51.100.0/24"], "%s": ["203.0.113.0/24"]}' % (A, A))
    caplog.set_level(logging.ERROR, logger="app.services.device")
    # Saving: private addresses are closed, as for any table that cannot be read.
    assert refused(A, "10.1.2.3") == UNREADABLE and refused(B, "10.1.2.3") == UNREADABLE
    assert "An organization is listed twice" in caplog.records[-1].getMessage()
    # Approving a site route: neither list is used.
    for route in ("198.51.100.0/28", "203.0.113.0/28"):
        with pytest.raises(ValueError, match="Invalid server-side VPN route allocations") as e:
            _approved_peer_routes(route, A)
        assert "An organization is listed twice" in str(e.value.__cause__)


def test_empty_table_changes_nothing(monkeypatch):
    for value in ("", "  ", "{}"):
        monkeypatch.setenv(SETTING, value)
        assert refused(A, "198.51.100.5") is None
