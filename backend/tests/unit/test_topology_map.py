"""What the network map is built from, without a router or a database."""

import asyncio

import pytest

from app.routers import topology
from app.routers.topology import _address_ranges, _read_neighbors


def test_devices_that_share_a_range_are_listed_once_and_never_paired():
    devices = [(f"d{i}", f"192.0.2.{i}") for i in range(1, 101)]
    devices += [("alone", "198.51.100.1"), ("six", "2001:db8::1"), ("name", "router.example")]
    (found,) = _address_ranges(devices)
    assert found.network == "192.0.2.0/24"
    assert found.devices == [f"d{i}" for i in range(1, 101)]


@pytest.mark.asyncio
async def test_neighbors_are_asked_for_a_few_at_a_time_and_failures_are_counted(monkeypatch):
    busy = most = 0

    async def ask(device, command, timeout):
        nonlocal busy, most
        busy += 1
        most = max(most, busy)
        await asyncio.sleep(0)
        busy -= 1
        if device == "r1":
            raise TimeoutError
        if device == "r2":
            return {"success": False, "error": "refused"}
        # An answer with no neighbors is an answer.
        return {"success": True, "data": [] if device == "r3" else [{"address": "192.0.2.9"}]}

    monkeypatch.setattr(topology.routeros_proxy, "execute_command", ask)
    found, unread = await _read_neighbors([f"r{i}" for i in range(300)])
    assert most <= topology.NEIGHBOR_READS
    assert (len(found), unread) == (298, 2)


@pytest.mark.asyncio
async def test_slow_routers_do_not_hold_up_the_map(monkeypatch):
    stopped = []

    async def ask(device, command, timeout):
        if device == "quick":
            return {"success": True, "data": [{"address": "192.0.2.9"}]}
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            stopped.append(device)
            raise

    monkeypatch.setattr(topology.routeros_proxy, "execute_command", ask)
    monkeypatch.setattr(topology, "NEIGHBOR_SECONDS", 0.05)
    found, unread = await _read_neighbors(["slow", "quick", "slower"])
    assert (list(found), unread) == (["quick"], 2)
    # What was given up on is not left running.
    assert sorted(stopped) == ["slow", "slower"]


@pytest.mark.asyncio
async def test_no_routers_asks_nothing():
    assert await _read_neighbors([]) == ({}, 0)
