"""The API reads TOD_VPN_SITE_ROUTES as the poller's check guard does.

The poller's list of the same values is `siteTableValues` in
`poller/internal/synthetic/sites_test.go`. A value belongs in both lists or in neither.
"""

import uuid

import pytest

from app.services.vpn_service import _approved_peer_routes, site_networks

SETTING = "TOD_VPN_SITE_ROUTES"
A = "00000000-0000-4000-8000-0000000000a1"


def table(items):
    return '{"%s": %s}' % (A, items)


# The same values, in the same order, as `siteTableValues` on the poller's side. Documentation
# ranges throughout; the one zone row is there because a zone is what it tests.
READABLE = [
    ("", []),
    ("   ", []),
    ("{}", []),
    (table("[]"), []),
    (table('["198.51.100.0/24"]'), [(A, "198.51.100.0/24")]),
    (
        table('["198.51.100.0/24", "2001:db8:a::/48"]'),
        [(A, "198.51.100.0/24"), (A, "2001:db8:a::/48")],
    ),
    (table('["198.51.100.7"]'), [(A, "198.51.100.7/32")]),
    # A key that is no organization's id: allotted to nobody.
    ('{"some-label": ["198.51.100.0/24"]}', [("some-label", "198.51.100.0/24")]),
    (" " + table('["198.51.100.0/24"]') + " ", [(A, "198.51.100.0/24")]),
    (table('["198.51.100.0/24"]') + "\n", [(A, "198.51.100.0/24")]),
    # An id in capitals is nobody's id either.
    ('{"%s": ["198.51.100.0/24"]}' % A.upper(), [(A.upper(), "198.51.100.0/24")]),
    # An IPv4 network written as mapped IPv6 is that IPv4 network.
    (table('["::ffff:198.51.100.0/120"]'), [(A, "198.51.100.0/24")]),
    (table('["0.0.0.0/0"]'), [(A, "0.0.0.0/0")]),
    (table('["::/0"]'), [(A, "::/0")]),
]
UNREADABLE = [
    "null",
    "[]",
    "{",
    table('"198.51.100.0/24"'),
    table('["198.51.100.7/24"]'),
    table('["198.51.100.0/33"]'),
    table('["site"]'),
    table('[""]'),
    table("null"),
    table('[["198.51.100.0/24"]]'),
    table('["198.51.100.0/255.255.255.0"]'),
    table('["fe80::1%eth0"]'),
    table("[5]"),
    table('["198.51.100.0/024"]'),
    table('["198.51.100.0/+24"]'),
    table('["198.51.100.0/"]'),
    table('[" 198.51.100.0/24"]'),
    table('["198.51.100.0/24 "]'),
    table('["198.051.100.0/24"]'),
    table('{"a": "198.51.100.0/24"}'),
    '"{}"',
    "5",
    "true",
    "{} x",
    table('["198.51.100.0/24"]')[:-1] + ",}",
    # An organization listed twice: keeping either list would leave the other's networks
    # belonging to nobody without anyone having said so.
    '{"%s": ["198.51.100.0/24"], "%s": ["203.0.113.128/25"]}' % (A, A),
    # The same key written with an escape is the same key.
    '{"a": ["198.51.100.0/24"], "\\u0061": ["203.0.113.128/25"]}',
]


@pytest.mark.parametrize("value,expected", READABLE)
def test_readable_table(monkeypatch, value, expected):
    monkeypatch.setenv(SETTING, value)
    assert [(owner, str(network)) for owner, network in site_networks()] == expected


def test_unset_is_an_empty_table(monkeypatch):
    monkeypatch.delenv(SETTING, raising=False)
    assert site_networks() == []


@pytest.mark.parametrize("value", UNREADABLE)
def test_unreadable_table(monkeypatch, value):
    monkeypatch.setenv(SETTING, value)
    with pytest.raises(ValueError):
        site_networks()
    # No site route is approved from a table that cannot be read.
    with pytest.raises(ValueError, match="Invalid server-side VPN route allocations"):
        _approved_peer_routes("198.51.100.0/28", uuid.UUID(A))


def test_route_approval_uses_the_table_as_read(monkeypatch):
    other = uuid.uuid4()
    monkeypatch.setenv(SETTING, table('["198.51.100.0/24"]'))
    assert _approved_peer_routes("198.51.100.30/28", uuid.UUID(A)) == ["198.51.100.16/28"]
    with pytest.raises(ValueError, match="outside"):
        _approved_peer_routes("198.51.100.30/28", other)
    # A set but blank value is an empty table, not a broken one.
    monkeypatch.setenv(SETTING, " ")
    with pytest.raises(ValueError, match="outside"):
        _approved_peer_routes("198.51.100.30/28", uuid.UUID(A))


def test_an_organization_listed_twice_is_said_in_words(monkeypatch):
    monkeypatch.setenv(SETTING, '{"%s": ["198.51.100.0/24"], "%s": []}' % (A, A))
    with pytest.raises(ValueError, match="An organization is listed twice"):
        site_networks()
