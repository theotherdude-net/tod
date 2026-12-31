"""The API reads TOD_DEVICE_DENY_CIDRS as the poller's check guard does.

The expected column is the guard's behaviour: `NewGuard` in
`poller/internal/synthetic/guard.go`, tested there by `TestGuardDenyListNormalizes`.
One setting must not have two meanings, so a change on either side has to change this table.

One difference is intended. A value with no entries reserves nothing in the API, while the
guard, which cannot run server checks without knowing the service networks, refuses them all.
"""

import asyncio
import ipaddress

import pytest
from fastapi import HTTPException

from app.services import device

SETTING = "TOD_DEVICE_DENY_CIDRS"
TARGETS = ("172.30.250.7", "198.51.100.7", "203.0.113.7")
EMPTY, UNREADABLE = "empty", "unreadable"
# value, then what the guard does: unreadable, or which of the three targets it refuses.
GUARD = [
    ("", EMPTY),
    (" ", EMPTY),
    (",", EMPTY),
    (" , ", EMPTY),
    ("172.30.250.0/24", "172.30.250.7"),
    (" 172.30.250.0/24 ", "172.30.250.7"),
    ("172.30.250.0/24, 192.0.2.0/24", "172.30.250.7"),
    ("172.30.250.0/24 ,192.0.2.0/24,", "172.30.250.7"),
    ("172.30.250.0/24 192.0.2.0/24", UNREADABLE),
    ("172.30.250.0 /24", UNREADABLE),
    ("172.30.250.9/24", "172.30.250.7"),
    ("172.30.250.9", ""),
    ("172.30.250.0/255.255.255.0", UNREADABLE),
    ("172.30.250.0/33", UNREADABLE),
    ("tod", UNREADABLE),
    ("172.30.250.0/24,tod", UNREADABLE),
    ("172.30.250.0/24;192.0.2.0/24", UNREADABLE),
    ("010.0.0.0/8", UNREADABLE),
    ("2001:db8::/32", ""),
    ("fe80::1%eth0", UNREADABLE),
    ("fe80::%eth0/64", UNREADABLE),
    ("::ffff:198.51.100.0/120", "198.51.100.7"),
    ("0.0.0.0/0", "172.30.250.7 198.51.100.7 203.0.113.7"),
    ('"172.30.250.0/24"', UNREADABLE),
    ("172.30.250.0/24\n", "172.30.250.7"),
    # Spellings Python's own parser takes and the guard does not.
    ("172.30.250.0/0.0.0.255", UNREADABLE),
    ("172.30.250.0/024", UNREADABLE),
    ("172.30.250.0/+24", UNREADABLE),
    ("172.30.250.0/", UNREADABLE),
    ("::ffff:198.51.100.7", "198.51.100.7"),
]


def refused(address):
    try:
        asyncio.run(device.require_allowed_network(None, None, ipaddress.ip_network(address)))
    except HTTPException as e:
        return e.status_code
    return None


@pytest.mark.parametrize("value,guard", GUARD)
def test_api_reads_the_list_as_the_guard_does(monkeypatch, value, guard):
    monkeypatch.setenv(SETTING, value)
    got = {address: refused(address) for address in TARGETS}
    if guard == UNREADABLE:
        assert got == dict.fromkeys(TARGETS, 503)
    else:
        # EMPTY is the intended difference: the API reserves nothing.
        reserved = () if guard == EMPTY else guard.split()
        assert got == {a: 403 if a in reserved else None for a in TARGETS}


def test_a_mapped_entry_reserves_the_ipv4_network_however_the_target_is_written(monkeypatch):
    monkeypatch.setenv(SETTING, "::ffff:198.51.100.0/120")
    assert refused("198.51.100.7") == refused("::ffff:198.51.100.7") == 403
    assert refused("198.51.101.1") is None
    # Fewer than 96 bits is an IPv6 network, as in the guard, and reserves no IPv4 address.
    monkeypatch.setenv(SETTING, "::ffff:0.0.0.0/90")
    assert refused("198.51.100.7") is None
