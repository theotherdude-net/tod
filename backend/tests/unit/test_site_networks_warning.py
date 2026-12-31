"""System health says how many recorded devices sit inside another organization's site network."""

import json
from unittest.mock import AsyncMock

import pytest

from app.services import system_checks

SETTING = "TOD_VPN_SITE_ROUTES"
NAME = "Site networks"
A, B = "00000000-0000-4000-8000-0000000000a1", "00000000-0000-4000-8000-0000000000b1"


class Session:
    def __init__(self, count):
        self.count, self.asked = count, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def scalar(self, statement, params):
        self.asked.append(params)
        if isinstance(self.count, Exception):
            raise self.count
        return self.count


@pytest.fixture
def line(monkeypatch):
    monkeypatch.delenv("TOD_DEVICE_DENY_CIDRS", raising=False)

    async def run(count):
        session = Session(count)
        monkeypatch.setattr(system_checks, "AdminAsyncSessionLocal", lambda: session)
        return await system_checks.site_networks_line(), session.asked

    return run


async def test_empty_table_means_no_line_and_no_query(line, monkeypatch):
    monkeypatch.delenv(SETTING, raising=False)
    assert await line(5) == (None, [])


async def test_devices_inside_anothers_network_are_counted_as_a_warning(line, monkeypatch):
    monkeypatch.setenv(SETTING, json.dumps({A: ["198.51.100.0/24"], B: ["2001:db8:b::/48"]}))
    found, asked = await line(2)
    assert found == dict(
        name=NAME,
        ok=False,
        detail="2 devices have an address inside a site network allotted to another "
        "organization. They are still polled. New and changed addresses there are refused.",
    )
    # Each network with the organization it is allotted to, as the table is read.
    assert asked == [dict(owners=[A, B], networks=["198.51.100.0/24", "2001:db8:b::/48"])]
    found, _ = await line(1)
    assert found["detail"].startswith("1 device has an address inside a site network")


async def test_none_inside_passes(line, monkeypatch):
    monkeypatch.setenv(SETTING, json.dumps({A: ["198.51.100.0/24"]}))
    found, _ = await line(0)
    assert found == dict(
        name=NAME, ok=True, detail="No device is inside another organization's site network"
    )


async def test_unreadable_table_and_failed_count_are_said_without_detail(line, monkeypatch):
    monkeypatch.setenv(SETTING, "{")
    found, asked = await line(0)
    assert asked == [] and found == dict(
        name=NAME,
        ok=False,
        detail="TOD_VPN_SITE_ROUTES cannot be read. Until it is corrected, no service check "
        "runs from the server and private addresses are refused for every organization.",
    )
    monkeypatch.setenv(SETTING, json.dumps({A: ["198.51.100.0/24"]}))
    found, _ = await line(RuntimeError("sensitive"))
    assert found == dict(
        name=NAME, ok=False, detail="Could not count devices in other organizations' site networks"
    )


async def test_report_carries_the_line(monkeypatch, isolated_health_checks):
    monkeypatch.setattr(system_checks, "dependencies", AsyncMock(side_effect=lambda: []))
    monkeypatch.setattr(system_checks, "reserved_networks", AsyncMock(return_value=None))
    monkeypatch.setattr(system_checks, "database_summary", AsyncMock(side_effect=ValueError))
    monkeypatch.setattr(
        system_checks,
        "site_networks_line",
        AsyncMock(return_value=dict(name=NAME, ok=True, detail="")),
    )
    assert NAME in [c["name"] for c in (await system_checks.report())["checks"]]


async def test_a_key_that_is_no_organization_id_is_named(line, monkeypatch):
    table = {
        A: ["198.51.100.0/24"],
        "some-label": ["203.0.113.0/25"],
        B.upper(): ["2001:db8:b::/48"],
    }
    monkeypatch.setenv(SETTING, json.dumps(table))
    found, asked = await line(0)
    # Their networks are still counted against every organization: nobody owns them.
    assert asked[0]["owners"] == [A, "some-label", B.upper()]
    assert found == dict(
        name=NAME,
        ok=False,
        detail='"00000000-0000-4000-8000-0000000000B1" and "some-label" in TOD_VPN_SITE_ROUTES '
        "match no organization, so their networks are refused for every organization. An "
        "organization id is written in lower case.",
    )
    found, _ = await line(2)
    assert found["detail"].startswith(
        "2 devices have an address inside a site network allotted to another organization. "
        "They are still polled. New and changed addresses there are refused. "
        '"00000000-0000-4000-8000-0000000000B1" and "some-label" in TOD_VPN_SITE_ROUTES match'
    )
    # One key, and many: at most three are named, each cut to 40 characters.
    monkeypatch.setenv(SETTING, json.dumps({"x" * 60: ["192.0.2.0/25"]}))
    found, _ = await line(0)
    assert found["detail"].startswith('"' + "x" * 40 + '…" in TOD_VPN_SITE_ROUTES matches no ')
    monkeypatch.setenv(SETTING, json.dumps({f"label-{n}": [f"192.0.2.{n}"] for n in range(5)}))
    found, _ = await line(0)
    assert found["detail"].startswith(
        '"label-0", "label-1", "label-2" and 2 more in TOD_VPN_SITE_ROUTES match no organization'
    )
