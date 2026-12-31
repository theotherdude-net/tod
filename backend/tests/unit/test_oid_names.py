"""Naming a page of stored traps costs a bounded amount of work, whatever the traps hold."""

import asyncio
import json
from pathlib import Path

from app.routers import telemetry
from app.routers.telemetry import _oid_names

BUNDLED = json.loads((Path(__file__).parents[2] / "mibs/names.json").read_text())
NAMES = {oid: name for oid, name, module, _ in BUNDLED if module != "SNMPv2-SMI"}


class Db:
    """Answers the name query from the bundled file and records what was asked."""

    def __init__(self):
        self.asked: list[list[str]] = []

    async def execute(self, statement, params):
        self.asked.append(params["oids"])
        rows = [(oid, NAMES[oid]) for oid in params["oids"] if oid in NAMES]
        return type("Result", (), {"all": lambda self: rows})()


def trap(trap_oid, *oids):
    varbinds = [[oid, "null", ""] for oid in oids]
    return dict(source="trap", attributes=dict(trap_oid=trap_oid, varbinds=varbinds))


def long_oid(seed: int) -> str:
    # 256 arcs in 511 characters, the longest the collector stores. Distinct from the third arc.
    arcs = ["1", "3"] + [str((seed >> (4 * i)) % 10) for i in range(6)] + ["1"] * 248
    return ".".join(arcs)


def named(items):
    db = Db()
    asyncio.run(_oid_names(db, items))
    return db


def test_a_page_of_long_oids_asks_for_a_bounded_number_of_prefixes():
    items = [
        trap(long_oid(i * 16 + 15), *(long_oid(i * 16 + v) for v in range(10))) for i in range(200)
    ]
    db = named(items)
    assert len(db.asked) == 1
    asked = db.asked[0]
    assert len(asked) == len(set(asked)) <= telemetry.PREFIXES
    assert all(len(prefix.split(".")) <= telemetry.ARCS for prefix in asked)
    # No bundled name covers these, so every trap is shown unnamed. None is an error.
    assert all(item["oid_names"] == {} for item in items)


def test_every_bundled_name_fits_inside_the_arcs_considered():
    assert max(len(oid.split(".")) for oid in NAMES) <= telemetry.ARCS


def test_ordinary_traps_are_named_by_their_longest_prefix():
    items = [
        trap(
            "1.3.6.1.6.3.1.1.5.3",
            "1.3.6.1.2.1.2.2.1.8.7",
            "1.3.6.1.2.1.31.1.1.1.1.7",
            "1.3.6.1.4.1.14988.1.1.99.1",
        ),
        dict(source="syslog", attributes={}),
    ]
    named(items)
    assert items[0]["oid_names"] == {
        "1.3.6.1.6.3.1.1.5.3": "linkDown",
        "1.3.6.1.2.1.2.2.1.8.7": "ifOperStatus.7",
        "1.3.6.1.2.1.31.1.1.1.1.7": "ifName.7",
    }
    assert "oid_names" not in items[1]


def test_a_name_is_found_under_an_index_longer_than_the_arcs_considered():
    oid = "1.3.6.1.2.1.2.2.1.8." + ".".join(["7"] * 40)
    items = [trap("1.3.6.1.6.3.1.1.5.3", oid)]
    db = named(items)
    assert items[0]["oid_names"][oid] == "ifOperStatus." + ".".join(["7"] * 40)
    assert all(len(prefix.split(".")) <= telemetry.ARCS for prefix in db.asked[0])


def test_oids_past_the_page_bound_are_unnamed_and_the_first_are_named():
    hostile = [trap(long_oid(i * 16 + 15), *(long_oid(i * 16 + v) for v in range(10))) for i in range(200)]  # fmt: skip
    first = trap("1.3.6.1.6.3.1.1.5.3", "1.3.6.1.2.1.2.2.1.8.7")
    last = trap("1.3.6.1.6.3.1.1.5.4", "1.3.6.1.2.1.2.2.1.8.9")
    items = [first, *hostile, last]
    db = named(items)
    assert len(db.asked[0]) <= telemetry.PREFIXES
    assert first["oid_names"] == {
        "1.3.6.1.6.3.1.1.5.3": "linkDown",
        "1.3.6.1.2.1.2.2.1.8.7": "ifOperStatus.7",
    }
    # Shown without names, as an unknown OID is. Never a shorter, less exact name.
    assert last["oid_names"] == {}


def test_a_page_without_traps_asks_nothing():
    db = named([dict(source="syslog", attributes={})])
    assert db.asked == []
