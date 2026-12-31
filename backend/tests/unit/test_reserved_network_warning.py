"""System health says how many recorded devices sit inside a network the operator reserved."""

from unittest.mock import AsyncMock

import pytest

from app.services import system_checks

SETTING = "TOD_DEVICE_DENY_CIDRS"
NAME = "Reserved networks"


class Session:
    def __init__(self, count):
        self.count, self.asked = count, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def scalar(self, statement, params=None):
        if statement is system_checks._OPEN_CHUNKS:
            raise RuntimeError("Storage permissions unavailable")
        if statement is not system_checks._INSIDE or params is None:
            pytest.fail("Unexpected reserved-network query")
        self.asked.append(params)
        if isinstance(self.count, Exception):
            raise self.count
        return self.count


@pytest.fixture
def report(monkeypatch, isolated_health_checks):
    row = dict(major=17, timescale="2.32.3", revision="069", db_bytes=0, age=1, routers=0,
               protected=0, verified=0)  # fmt: skip
    monkeypatch.setattr(system_checks, "dependencies", AsyncMock(side_effect=lambda: []))
    monkeypatch.setattr(system_checks, "database_summary", AsyncMock(return_value=row))

    async def run(count):
        session = Session(count)
        monkeypatch.setattr(system_checks, "AdminAsyncSessionLocal", lambda: session)
        found = [c for c in (await system_checks.report())["checks"] if c["name"] == NAME]
        return found, session.asked

    return run


async def test_no_list_means_no_line_and_no_query(report, monkeypatch):
    monkeypatch.delenv(SETTING, raising=False)
    assert await report(5) == ([], [])


async def test_devices_inside_are_counted_as_a_warning(report, monkeypatch):
    monkeypatch.setenv(SETTING, "192.0.2.9/24, ::ffff:198.51.100.0/120")
    found, asked = await report(3)
    assert found == [
        dict(
            name=NAME,
            ok=False,
            detail="3 devices have an address inside a reserved network. They are still "
            "polled. New and changed addresses there are refused.",
        )
    ]
    # The networks as the list is read, never the raw text.
    assert asked == [dict(networks=["192.0.2.0/24", "198.51.100.0/24"])]
    found, _ = await report(1)
    assert found[0]["detail"].startswith("1 device has an address inside a reserved network.")


async def test_none_inside_passes(report, monkeypatch):
    monkeypatch.setenv(SETTING, "192.0.2.0/24")
    found, _ = await report(0)
    assert found == [dict(name=NAME, ok=True, detail="No device is inside a reserved network")]


async def test_unreadable_list_and_failed_count_are_said_without_detail(report, monkeypatch):
    monkeypatch.setenv(SETTING, "192.0.2.0/24,nonsense")
    found, asked = await report(0)
    assert asked == [] and found == [
        dict(
            name=NAME,
            ok=False,
            detail="The list of reserved networks is not valid. Every new and changed "
            "address is refused.",
        )
    ]
    monkeypatch.setenv(SETTING, "192.0.2.0/24")
    found, _ = await report(RuntimeError("sensitive"))
    assert found == [
        dict(name=NAME, ok=False, detail="Could not count devices in reserved networks")
    ]
