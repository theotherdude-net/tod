"""Where a correlation group's alerts go, and when a change of level is recorded. Both pure."""

import random
from uuid import UUID

import pytest

from app.services.correlation import LEVELS, RULE_VERSION
from app.services.incident_groups import LIMIT, level_row, place
from app.services.incidents import QUIET, assign

from .test_correlation import alert, at, outage, run


def group(members, kind="device", root="root", level="likely", planned=None):
    return dict(kind=kind, root=root, level=level, members=list(members), planned=planned)


def incident(n, state="open", pairs=(), ids=(), opened=-60, quiet_since=0):
    return dict(
        id=UUID(int=n),
        state=state,
        opened_at=at(opened),
        last_activity_at=at(quiet_since),
        alerts=set(pairs),
        alert_ids=set(ids),
    )


def placed(rows):
    return [(r["alert_id"], r["incident"], r["role"], r["reason"]) for r in rows]


SITE = outage()
ROOT, C1, C2 = SITE["alerts"]


def test_a_new_group_opens_one_incident_triggered_by_the_alert_on_its_root():
    found = run(**SITE)
    assert len(found) == 1 and found[0]["root"] == "root"
    # The child fired first here. The root's own alert is still the trigger.
    early = alert("a-c0", "c2", -1)
    members = group(["a-c0", "a-root", "a-c1", "a-c2"])
    assert placed(place(members, [C1, ROOT, early, C2], [])) == [
        ("a-c0", None, "symptom", "same_group"),
        ("a-root", None, "trigger", "first"),
        ("a-c1", None, "symptom", "same_group"),
        ("a-c2", None, "symptom", "same_group"),
    ]
    # What correlate itself returned for the site places the same way.
    assert placed(place(found[0], SITE["alerts"], [])) == [
        ("a-root", None, "trigger", "first"),
        ("a-c1", None, "symptom", "same_group"),
        ("a-c2", None, "symptom", "same_group"),
    ]


@pytest.mark.parametrize(
    "kind,root",
    [
        ("link", {"device": "root", "port": "ether1"}),
        # A vantage may carry an id that a device also has. It is not that device.
        ("vantage", "c2"),
        ("none", None),
        # A parent named as root with no alert of its own.
        ("device", "upstream"),
    ],
)
def test_without_an_alert_on_a_root_device_the_first_to_fire_is_the_trigger(kind, root):
    rows = place(group(["a-c1", "a-c2"], kind, root), [C2, C1], [])
    assert placed(rows) == [
        ("a-c1", None, "trigger", "first"),
        ("a-c2", None, "symptom", "same_group"),
    ]


def test_alerts_that_fire_together_are_ordered_by_id():
    b, a = alert("b", "c1", 1), alert("a", "c2", 1)
    assert [r["alert_id"] for r in place(group(["a", "b"], "none", None), [b, a], [])] == ["a", "b"]


def test_late_alerts_join_the_incident_that_holds_the_group():
    here = incident(1, ids=["a-root"], pairs=[("root", "offline")])
    elsewhere = incident(2, ids=["other"], pairs=[("far", "offline")], opened=-120)
    for incidents in ([here, elsewhere], [elsewhere, here]):
        assert placed(place(group(["a-root", "a-c1", "a-c2"]), [C2, C1], incidents)) == [
            ("a-c1", UUID(int=1), "symptom", "same_group"),
            ("a-c2", UUID(int=1), "symptom", "same_group"),
        ]
    # A recovered incident that holds the group still takes its late alerts.
    quiet = incident(1, "recovered", ids=["a-root"], pairs=[("root", "offline")])
    assert {r["incident"] for r in place(group(["a-root", "a-c1"]), [C1], [quiet])} == {UUID(int=1)}


def test_a_group_spread_over_two_incidents_joins_the_one_opened_first_and_moves_nothing():
    first = incident(7, ids=["a-root"], opened=-30)
    second = incident(3, ids=["a-c1"], opened=-20)
    same_moment = incident(5, ids=["a-c1"], opened=-30)
    for incidents in ([first, second], [second, first]):
        rows = place(group(["a-root", "a-c1", "a-c2"]), [C2], incidents)
        assert placed(rows) == [("a-c2", UUID(int=7), "symptom", "same_group")]
    # Opened at the same moment: the lower id, whatever the order given.
    for incidents in ([first, same_moment], [same_moment, first]):
        assert place(group(["a-root", "a-c1", "a-c2"]), [C2], incidents)[0]["incident"] == UUID(
            int=5
        )


def test_holding_the_group_counts_before_an_incident_on_the_same_device():
    same_device = incident(1, pairs=[("c2", "cpu_load")], ids=["x"], opened=-90)
    holds = incident(2, pairs=[("root", "offline")], ids=["a-root"], opened=-10)
    rows = place(group(["a-root", "a-c2"]), [C2], [same_device, holds])
    assert placed(rows) == [("a-c2", UUID(int=2), "symptom", "same_group")]


def test_a_group_no_incident_holds_follows_the_rule_for_a_single_alert():
    # The whole group goes where its first matching alert goes, and that alert says why.
    busy = incident(4, pairs=[("c1", "cpu_load")], ids=["x"])
    assert placed(place(group(["a-root", "a-c1", "a-c2"]), [ROOT, C1, C2], [busy])) == [
        ("a-root", UUID(int=4), "symptom", "same_group"),
        ("a-c1", UUID(int=4), "related", "same_device"),
        ("a-c2", UUID(int=4), "symptom", "same_group"),
    ]
    again = incident(6, "recovered", pairs=[("root", "offline")], ids=["old"], quiet_since=-1)
    assert placed(place(group(["a-root", "a-c1"]), [ROOT, C1], [again])) == [
        ("a-root", UUID(int=6), "related", "recurred"),
        ("a-c1", UUID(int=6), "symptom", "same_group"),
    ]
    # Past the quiet period the recovered incident takes nothing back.
    long_ago = incident(6, "recovered", pairs=[("root", "offline")], ids=["old"])
    long_ago["last_activity_at"] = ROOT["fired_at"] - QUIET
    assert {r["incident"] for r in place(group(["a-root", "a-c1"]), [ROOT, C1], [long_ago])} == {
        None
    }


@pytest.mark.parametrize("metric", ["offline", "cpu_load"])
def test_one_alert_alone_is_placed_exactly_as_a_single_alert_is_today(metric):
    lone = alert("a-1", "root", 5, metric)
    quiet = incident(1, "recovered", pairs=[("root", "offline")], ids=["old"], quiet_since=0)
    current = incident(2, pairs=[("root", "memory")], ids=["m"], opened=-90)
    for incidents in ([], [quiet], [current], [quiet, current], [current, quiet]):
        found = run([lone])
        assert len(found) == 1
        assert placed(place(found[0], [lone], incidents)) == [
            ("a-1", *assign(lone, incidents, None))
        ]


def test_the_same_rows_in_any_order_give_the_same_answer():
    alerts = [alert(f"a-{n:02d}", f"d{n % 7}", n % 3) for n in range(30)]
    incidents = [
        incident(n, ids=[f"held-{n}"], pairs=[(f"d{n}", "offline")], opened=-n) for n in range(5)
    ]
    members = group([a["id"] for a in alerts] + ["held-3", "held-1"], "none", None)
    wanted = place(members, alerts, incidents)
    assert {r["incident"] for r in wanted} == {UUID(int=3)}
    shuffle = random.Random(6)
    for _ in range(20):
        shuffle.shuffle(alerts)
        shuffle.shuffle(incidents)
        shuffle.shuffle(members["members"])
        assert place(members, alerts, incidents) == wanted


def test_nothing_given_is_changed_and_nothing_to_place_is_nothing():
    here = incident(1, ids=["a-root"], pairs=[("root", "offline")])
    members, alerts = group(["a-root", "a-c1"]), [C1]
    before = repr((members, alerts, here))
    place(members, alerts, [here])
    assert repr((members, alerts, here)) == before
    assert place(members, [], [here]) == []


def test_an_alert_from_outside_the_group_and_an_unknown_level_are_refused():
    with pytest.raises(ValueError):
        place(group(["a-root"]), [ROOT, C1], [])
    with pytest.raises(ValueError):
        place(group(["a-root"], level="certain"), [ROOT], [])


def test_a_group_that_maintenance_holds_entirely_opens_no_incident():
    held = [alert("a-root", "root", 0, held=60), alert("a-c1", "c1", 1, held=60)]
    found = run(held, SITE["links"], SITE["health"])
    assert [g["level"] for g in found] == ["planned"] and found[0]["planned"]["not_held"] == []
    assert place(found[0], held, []) == []
    # An incident that already has one of its alerts still receives the other.
    here = incident(1, ids=["a-root"], pairs=[("root", "offline")])
    assert placed(place(found[0], held[1:], [here])) == [
        ("a-c1", UUID(int=1), "symptom", "same_group")
    ]


def test_a_planned_group_with_an_alert_that_is_not_held_opens_its_incident():
    partly = [alert("a-root", "root", 0, held=60), alert("a-c1", "c1", 1)]
    found = run(partly, SITE["links"], SITE["health"])
    assert [g["level"] for g in found] == ["planned"] and found[0]["planned"]["not_held"] == [
        "a-c1"
    ]
    assert placed(place(found[0], partly, [])) == [
        ("a-root", None, "trigger", "first"),
        ("a-c1", None, "symptom", "same_group"),
    ]


# The record of a level


def test_the_first_level_and_an_unchanged_level_write_nothing():
    for level in LEVELS:
        assert level_row(None, level, 0, RULE_VERSION) is None
        assert level_row(level, level, 0, RULE_VERSION) is None
    # No verdict this time is not a level.
    assert level_row("likely", None, 0, RULE_VERSION) is None


def test_every_change_of_level_is_one_row_naming_both_levels_and_the_rule():
    for before in LEVELS:
        for after in LEVELS:
            if before != after:
                assert level_row(before, after, 3, 6) == dict(
                    action="level_changed", detail={"from": before, "to": after, "rule_version": 6}
                )


def test_a_planned_level_is_recorded_as_planned_and_as_nothing_else():
    for other in ("likely", "possible", "unknown"):
        into, out = level_row(other, "planned", 0, 6), level_row("planned", other, 0, 6)
        assert into["detail"]["to"] == "planned" and out["detail"]["from"] == "planned"
        assert list(into["detail"].values()).count("planned") == 1
    # A word this file does not know is refused, never recorded as one it does.
    for before, after in (("likely", "held"), ("certain", "likely"), ("", "likely")):
        with pytest.raises(ValueError):
            level_row(before, after, 0, 6)


def test_after_twenty_rows_one_more_says_the_rest_are_not_recorded():
    assert LIMIT == 20
    rows = [level_row("possible", "likely", n, 6) for n in range(LIMIT + 3)]
    assert [r and r["action"] for r in rows] == (
        ["level_changed"] * LIMIT + ["level_changes_not_recorded", None, None]
    )
    assert rows[LIMIT] == dict(action="level_changes_not_recorded", detail={"after": 20})
    # A level that flaps for an hour of sweeps leaves 21 rows.
    recorded, level = 0, "possible"
    for n in range(240):
        new = ("likely", "possible")[n % 2]
        if level_row(level, new, recorded, 6):
            recorded += 1
        level = new
    assert recorded == LIMIT + 1


def test_the_names_are_the_two_the_table_allows_without_a_person():
    names = {level_row("possible", "likely", n, 6)["action"] for n in (0, LIMIT)}
    assert names == {"level_changed", "level_changes_not_recorded"}
