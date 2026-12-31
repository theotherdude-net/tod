"""Flow interface numbers linked to polled interface names, and the counter comparison."""

from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import metrics_subscriber

from .test_flows_api import top  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
LATER = "This interface number was linked to its name after the window began."
FEW = "Too few interface counter readings in this window."
RESTARTED = "The interface counter restarted in this window."


async def polled(s, at, interfaces, device=None, tenant=None):
    await metrics_subscriber._insert_interface_metrics(
        s["db"],
        dict(
            device_id=str((device or s["device"]).id),
            tenant_id=(tenant or s["owner"])["tenant_id"],
            collected_at=at.isoformat(),
            interfaces=interfaces,
        ),
    )
    await s["db"].commit()


async def links(s, device=None):
    found = await s["db"].execute(
        text("SELECT if_index,name,since FROM flow_interfaces WHERE device_id=:d ORDER BY 1"),
        dict(d=(device or s["device"]).id),
    )
    return [tuple(r) for r in found.all()]


def ether(index=None, name="ether1", rx=0, tx=0):
    row = dict(name=name, rx_bytes=rx, tx_bytes=tx, running=True, type="ether")
    return row if index is None else dict(row, index=index)


@pytest.fixture
async def linked(top):  # noqa: F811
    yield top
    await top["db"].rollback()
    for table in ("flow_interfaces", "interface_metrics"):
        await top["db"].execute(
            text(f"DELETE FROM {table} WHERE tenant_id=ANY(:t)"),
            dict(t=[top["owner"]["tenant_id"], top["other"]["tenant_id"]]),
        )
    await top["db"].commit()


async def test_a_poll_links_numbers_to_names_and_remembers_when_a_name_changed(linked):
    s = linked
    t0 = s["now"] - timedelta(hours=3)
    # A device polled over SNMP sends no number and is not linked.
    await polled(s, t0, [ether(2), ether(10, "vlan106"), ether(None, "snmp1"), ether(0, "zero")])
    assert await links(s) == [(2, "ether1", t0), (10, "vlan106", t0)]
    # The same names an hour later change nothing.
    await polled(s, t0 + timedelta(hours=1), [ether(2), ether(10, "vlan106")])
    assert await links(s) == [(2, "ether1", t0), (10, "vlan106", t0)]
    # RouterOS can give a removed interface's number to a new one after a reboot.
    t2 = t0 + timedelta(hours=2)
    await polled(s, t2, [ether(2), ether(10, "vlan200")])
    assert await links(s) == [(2, "ether1", t0), (10, "vlan200", t2)]
    # An older message delivered late never moves a link backward.
    await polled(s, t0 + timedelta(minutes=90), [ether(10, "vlan106")])
    assert await links(s) == [(2, "ether1", t0), (10, "vlan200", t2)]


async def test_links_belong_to_one_organization_and_go_with_the_device(linked):
    s = linked
    t0 = s["now"] - timedelta(hours=3)
    await polled(s, t0, [ether(2)])
    await polled(s, t0, [ether(2, "wan")], device=s["theirs"], tenant=s["other"])
    assert await links(s) == [(2, "ether1", t0)] and await links(s, s["theirs"]) == [(2, "wan", t0)]
    # Each organization's reader sees only its own name for the same number.
    await s["add"]("198.51.100.7", "203.0.113.1", 1000, in_if=2)
    mine = (await s["get"](interface=2)).json()["coverage"]
    assert mine["interface"] == dict(index=2, name="ether1")
    theirs = s["theirs"].id
    # The app role is held to its organization by the database itself.
    await s["db"].execute(text("SET LOCAL ROLE app_user"))
    await s["db"].execute(
        text("SELECT set_config('app.current_tenant',:t,true)"), dict(t=s["other"]["tenant_id"])
    )
    seen = await s["db"].execute(text("SELECT name FROM flow_interfaces"))
    assert seen.scalars().all() == ["wan"]
    with pytest.raises(Exception, match="permission denied"):
        await s["db"].execute(text("DELETE FROM flow_interfaces"))
    await s["db"].rollback()
    await s["db"].execute(text("DELETE FROM devices WHERE id=:d"), dict(d=theirs))
    await s["db"].commit()
    gone = await s["db"].scalar(
        text("SELECT count(*) FROM flow_interfaces WHERE device_id=:d"), dict(d=theirs)
    )
    assert gone == 0


async def test_flows_are_compared_with_the_interface_counter_only_when_that_is_sound(linked):
    s = linked
    now = s["now"]
    ask = dict(interface=2, **{"from": (now - timedelta(hours=1)).isoformat()})

    async def compared(**more):
        r = await s["get"](**(ask | more))
        assert r.status_code == 200, r.text
        c = r.json()["coverage"]
        return c["interface"], c["compared_with_interface_counter"]

    # 6,000 bytes in and 3,000 out through interface 2, spread over the half hour that the
    # counter readings cover. Flows before and after those readings are not compared.
    for age in range(41, 11, -1):
        await s["add"]("198.51.100.7", "203.0.113.1", 200, age=age, in_if=2, out_if=3)
        await s["add"]("203.0.113.1", "198.51.100.7", 100, age=age, in_if=3, out_if=2)
    await s["add"]("198.51.100.7", "203.0.113.1", 5000, age=55, in_if=2, out_if=3)
    await s["add"]("198.51.100.9", "203.0.113.1", 7777, age=20, in_if=4, out_if=5)
    unlinked = "Interface names are not linked to flow interface numbers."
    assert await compared() == (dict(index=2, name=None), dict(ratio=None, reason=unlinked))

    # Linked two hours ago. Counters: 6,400 received and 3,600 sent over the same half hour.
    await polled(s, now - timedelta(hours=2), [ether(2, rx=1_000_000, tx=2_000_000)])
    assert await compared() == (dict(index=2, name="ether1"), dict(ratio=None, reason=FEW))
    for n, age in enumerate(range(41, 10, -5)):
        await polled(
            s,
            now - timedelta(minutes=age),
            [ether(2, rx=5_000_000 + n * 1066 + (4 if n == 6 else 0), tx=9_000_000 + n * 600)],
        )
    # 9,000 flow bytes against 6,400 + 3,600 counted.
    assert await compared() == (dict(index=2, name="ether1"), dict(ratio=0.9, reason=None))
    # Without an interface nothing is compared.
    r = (await s["get"](**{"from": ask["from"]})).json()["coverage"]
    assert r["interface"] is None and r["compared_with_interface_counter"]["ratio"] is None
    # A window that begins before the link is not given today's name.
    early = (now - timedelta(hours=3)).isoformat()
    assert await compared(**{"from": early}) == (
        dict(index=2, name=None), dict(ratio=None, reason=LATER),
    )  # fmt: skip
    # Sampled flows are compared by their estimate.
    await s["db"].execute(
        text("UPDATE flow_minutes SET bytes_estimated=bytes*2 WHERE device_id=:d"),
        dict(d=s["device"].id),
    )
    await s["db"].commit()
    assert (await compared())[1] == dict(ratio=1.8, reason=None)
    # A counter that went backward restarted. No ratio is guessed across it.
    await polled(s, now - timedelta(minutes=8), [ether(2, rx=10, tx=10)])
    assert (await compared())[1] == dict(ratio=None, reason=RESTARTED)
    # The second device has the same number and no link.
    await s["add"]("198.51.100.7", "203.0.113.1", 10, in_if=2, dev=s["second"])
    assert await compared(device_id=str(s["second"].id)) == (
        dict(index=2, name=None), dict(ratio=None, reason=unlinked),
    )  # fmt: skip


async def test_an_interface_asked_for_by_name_filters_only_when_the_name_is_linked(linked):
    s = linked
    now = s["now"]
    hour = {"from": (now - timedelta(hours=1)).isoformat()}
    await s["add"]("198.51.100.7", "203.0.113.1", 600, in_if=2, out_if=3)
    await s["add"]("198.51.100.8", "203.0.113.1", 400, in_if=4, out_if=5)
    await polled(s, now - timedelta(hours=2), [ether(2), ether(4, "bridge")])

    async def named(name, **more):
        r = await s["get"](**(hour | dict(interface_name=name) | more))
        assert r.status_code == 200, r.text
        r = r.json()
        c = r["coverage"]
        return (
            [i["bytes"] for i in r["items"]],
            c["interface"],
            c["compared_with_interface_counter"]["reason"],
        )

    assert await named("ether1") == ([600], dict(index=2, name="ether1"), FEW)
    assert await named("bridge") == ([400], dict(index=4, name="bridge"), FEW)
    # A name TOD cannot tie to a number filters nothing, and the reply says so.
    unlinked = "Interface names are not linked to flow interface numbers."
    assert await named("ether9") == ([600, 400], None, unlinked)
    # Nor is a window that began before the link narrowed to today's number.
    early = {"from": (now - timedelta(hours=3)).isoformat()}
    assert await named("ether1", **early) == ([600, 400], None, LATER)
    # Another organization's link with the same name changes nothing here.
    await polled(s, now - timedelta(hours=2), [ether(4, "ether1")], s["theirs"], s["other"])
    assert (await named("ether1"))[1] == dict(index=2, name="ether1")
    for bad in (
        dict(interface_name="ether1", interface=2),
        dict(interface_name="ether1", device_id=None),
        dict(interface_name=""),
        dict(interface_name="x" * 256),
    ):
        assert (await s["get"](**(hour | bad))).status_code == 422, bad


async def test_the_service_role_that_stores_polls_can_write_the_link(linked, service_engine):
    """The consumer runs as tod_service. A superuser session proves nothing about its grants."""
    s = linked
    t0 = s["now"] - timedelta(hours=1)
    async with AsyncSession(service_engine) as service:
        for at, name in ((t0, "ether2"), (t0 + timedelta(minutes=1), "renamed")):
            assert await service.scalar(text("SELECT current_user")) == "tod_service"
            await polled(dict(s, db=service), at, [ether(2, name, rx=1, tx=1)])
    assert await links(s) == [(2, "renamed", t0 + timedelta(minutes=1))]
    assert not await s["db"].scalar(
        text("SELECT has_table_privilege('poller_user','flow_interfaces','SELECT,INSERT,UPDATE')")
    )


async def test_a_poll_that_changes_no_name_writes_nothing_to_the_links(linked):
    s = linked
    t0 = s["now"] - timedelta(hours=3)
    await polled(s, t0, [ether(1), ether(2, "ether2")])
    # A row version that a later statement locked or rewrote carries that statement's mark.
    marks = text(
        "SELECT if_index,xmin::text,xmax::text FROM flow_interfaces WHERE device_id=:d ORDER BY 1"
    )
    before = (await s["db"].execute(marks, dict(d=s["device"].id))).all()
    await s["db"].commit()
    for minute in (1, 2, 3):
        await polled(s, t0 + timedelta(minutes=minute), [ether(1), ether(2, "ether2")])
    assert (await s["db"].execute(marks, dict(d=s["device"].id))).all() == before
    assert [r[2] for r in before] == ["0", "0"]
    # A changed name and a new number are still stored.
    await polled(s, t0 + timedelta(minutes=4), [ether(1), ether(2, "sfp1"), ether(3, "ether3")])
    assert [(i, n) for i, n, _ in await links(s)] == [(1, "ether1"), (2, "sfp1"), (3, "ether3")]
