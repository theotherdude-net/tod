"""The network as recorded at a past time, and the difference between two such times.

Pure functions over plain rows. Device ids are opaque. No clock, database or model is used.
"""

import ast
import copy
import inspect
from datetime import UTC, datetime, timedelta

import pytest

from app.services import topology_at
from app.services.topology_at import DECLARED, DIRECTED, METHODS, as_of, compare

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def link(a, b, method="neighbor", start=0, stop=None, seen=None, a_port="ether1", b_port="ether2"):
    """A stored link. `seen` is the minute of the latest run that saw it."""
    declared = method in DECLARED
    return dict(
        id=f"{a}>{b}:{method}:{a_port}:{start}",
        a_device=a,
        b_device=b,
        b_identity=None,
        a_port=a_port,
        b_port=b_port,
        method=method,
        valid_from=at(start),
        valid_to=None if stop is None else at(stop),
        last_confirmed=None if declared or seen is None else at(seen),
    )


def period(device, start, last, ok=True, reason=None, method="neighbor"):
    return dict(
        device_id=device,
        method=method,
        start=at(start),
        last=at(last),
        ok=ok,
        reason=None if ok else (reason or "timeout"),
    )


def one(result):
    assert len(result["links"]) == 1, result["links"]
    return result["links"][0]


def states(result):
    return [(u["device"], u["method"], u["state"]) for u in result["unknown"]]


# ── which links held at the time ─────────────────────────────────────────────────────────────


def test_a_link_holds_from_its_start_up_to_but_not_at_its_end():
    rows = [link("r1", "r2", start=0, stop=60, seen=45)]
    runs = [period("r1", 0, 600)]
    assert as_of(at(-1), rows, runs)["links"] == []
    assert one(as_of(at(0), rows, runs))["id"] == rows[0]["id"]
    assert one(as_of(at(59), rows, runs))["id"] == rows[0]["id"]
    assert as_of(at(60), rows, runs)["links"] == []


def test_an_open_link_holds_at_any_later_time():
    rows = [link("r1", "r2", start=0, seen=600)]
    assert one(as_of(at(600), rows, [period("r1", 0, 600)]))["valid_to"] is None


def test_the_stored_keys_come_back_unchanged_and_the_inputs_are_not_altered():
    rows = [link("r1", "r2", seen=30), link("r1", None, seen=30, a_port="ether5")]
    rows[1]["b_identity"] = "switch-in-cabinet"
    runs = [period("r1", 0, 30)]
    kept = copy.deepcopy((rows, runs))
    out = as_of(at(30), rows, runs)["links"]
    assert (rows, runs) == kept
    for given in rows:
        found = next(r for r in out if r["id"] == given["id"])
        assert {k: found[k] for k in given} == given
        assert set(found) == set(given) | {"confidence"}


# ── confidence, one case for each value ──────────────────────────────────────────────────────


def test_confirmed_inside_a_successful_period():
    result = as_of(at(45), [link("r1", "r2", seen=60)], [period("r1", 0, 60)])
    assert one(result)["confidence"] == "confirmed"
    assert result["unknown"] == []


def test_confirmed_between_the_last_success_and_the_next_run():
    runs = [period("r1", 0, 60), period("r1", 75, 120, ok=False)]
    assert one(as_of(at(70), [link("r1", "r2", seen=60)], runs))["confidence"] == "confirmed"


def test_failed_discovery_keeps_the_link_as_last_known_with_when_it_was_last_seen():
    """An hour of failed discovery: the link is not confirmed, and it is not removed."""
    rows = [link("r1", "r2", seen=60)]
    runs = [period("r1", 0, 60), period("r1", 75, 135, ok=False, reason="timeout")]
    result = as_of(at(100), rows, runs)
    found = one(result)
    assert (found["confidence"], found["last_confirmed"]) == ("last_known", at(60))
    assert result["unknown"] == [
        dict(device="r1", method="neighbor", state="failed", reason="timeout")
    ]


def test_a_failed_period_wins_over_a_success_that_ended_within_the_half_hour():
    runs = [period("r1", 0, 60), period("r1", 75, 135, ok=False)]
    assert one(as_of(at(80), [link("r1", "r2", seen=60)], runs))["confidence"] == "last_known"


def test_a_later_confirmation_is_not_shown_for_an_earlier_time():
    """The link was seen again after discovery recovered. At the failed time only the earlier
    confirmation is known."""
    rows = [link("r1", "r2", seen=300)]
    runs = [period("r1", 0, 60), period("r1", 75, 135, ok=False), period("r1", 150, 300)]
    found = one(as_of(at(100), rows, runs))
    assert (found["confidence"], found["last_confirmed"]) == ("last_known", at(60))
    assert one(as_of(at(200), rows, runs))["last_confirmed"] == at(200)


def test_no_earlier_confirmation_is_known_when_discovery_had_never_succeeded():
    rows = [link("r1", "r2", method="unifi", start=0, seen=300)]
    runs = [period("r1", 0, 60, ok=False, method="unifi"), period("r1", 75, 300, method="unifi")]
    found = one(as_of(at(30), rows, runs))
    assert (found["confidence"], found["last_confirmed"]) == ("last_known", None)


def test_runs_that_succeed_without_seeing_the_link_leave_it_last_known():
    """Still open because one miss does not close a link, yet no longer confirmed."""
    result = as_of(at(100), [link("r1", "r2", seen=60)], [period("r1", 0, 100)])
    found = one(result)
    assert (found["confidence"], found["last_confirmed"]) == ("last_known", at(60))
    assert result["unknown"] == []


def test_no_run_near_the_time_is_last_known_and_said_so():
    """The collector stopped: the last period ended long before."""
    result = as_of(at(200), [link("r1", "r2", seen=60)], [period("r1", 0, 60)])
    assert one(result)["confidence"] == "last_known"
    assert states(result) == [("r1", "neighbor", "no_run")]


def test_the_half_hour_after_the_last_run_is_the_boundary():
    rows, runs = [link("r1", "r2", seen=60)], [period("r1", 0, 60)]
    assert one(as_of(at(90), rows, runs))["confidence"] == "confirmed"
    assert one(as_of(at(91), rows, runs))["confidence"] == "last_known"


def test_not_recorded_only_before_the_first_period():
    """History starts at the upgrade: earlier times say not recorded."""
    rows = [link("r1", "r2", start=-600, seen=60)]
    runs = [period("r1", 0, 60)]
    result = as_of(at(-1), rows, runs)
    assert one(result)["confidence"] == "not_recorded"
    assert states(result) == [("r1", "neighbor", "not_recorded")]
    assert states(as_of(at(0), rows, runs)) == []


def test_a_device_that_should_have_runs_and_has_none_is_not_recorded():
    result = as_of(at(0), [], [], expected=[("r9", "neighbor")])
    assert states(result) == [("r9", "neighbor", "not_recorded")]


def test_expired_periods_say_run_records_are_no_longer_kept():
    """The first period is always kept, the middle ones have gone, recent ones remain."""
    rows = [link("r1", "r2", start=0, seen=9000)]
    runs = [period("r1", 0, 60), period("r1", 8000, 9000)]
    result = as_of(at(4000), rows, runs, kept_since=at(7000))
    assert one(result)["confidence"] == "expired"
    assert states(result) == [("r1", "neighbor", "expired")]


def test_expired_is_told_apart_from_not_recorded_and_from_no_run():
    rows = [link("r1", "r2", start=-600, seen=9000)]
    runs = [period("r1", 0, 60), period("r1", 8000, 9000)]
    seen = {
        minute: one(as_of(at(minute), rows, runs, kept_since=at(7000)))["confidence"]
        for minute in (-10, 30, 4000, 7500, 8500)
    }
    assert seen == {
        -10: "not_recorded",
        30: "confirmed",
        4000: "expired",
        7500: "last_known",
        8500: "confirmed",
    }


def test_without_a_retention_horizon_nothing_is_called_expired():
    rows = [link("r1", "r2", start=0, seen=9000)]
    runs = [period("r1", 0, 60), period("r1", 8000, 9000)]
    assert one(as_of(at(4000), rows, runs))["confidence"] == "last_known"


@pytest.mark.parametrize("method", sorted(DECLARED))
def test_a_declared_link_needs_no_run(method):
    result = as_of(at(500), [link("r1", "r2", method=method)], [])
    found = one(result)
    assert (found["confidence"], found["last_confirmed"]) == ("declared", None)
    assert result["unknown"] == []


def test_each_method_is_judged_by_its_own_periods():
    rows = [link("ap1", "sw1", method="unifi", seen=60), link("ap1", "r2", seen=60)]
    runs = [period("ap1", 0, 60, method="unifi"), period("ap1", 0, 60, ok=False)]
    found = {r["method"]: r["confidence"] for r in as_of(at(30), rows, runs)["links"]}
    assert found == {"unifi": "confirmed", "neighbor": "last_known"}


def test_each_device_is_judged_by_its_own_periods():
    rows = [link("r1", "r2", seen=60), link("r3", "r2", seen=60)]
    runs = [period("r1", 0, 60), period("r3", 0, 60, ok=False)]
    found = {r["a_device"]: r["confidence"] for r in as_of(at(30), rows, runs)["links"]}
    assert found == {"r1": "confirmed", "r3": "last_known"}


def test_every_confidence_value_is_a_known_one():
    assert topology_at.CONFIDENCE == (
        "confirmed",
        "declared",
        "last_known",
        "not_recorded",
        "expired",
    )


# ── a kind of link nobody records ────────────────────────────────────────────────────────────


def test_a_method_without_a_recorder_says_that_kind_is_not_recorded():
    recorded = METHODS - {"unifi", "wireless"}
    result = as_of(at(30), [link("r1", "r2", seen=60)], [period("r1", 0, 60)], recorded=recorded)
    assert result["unknown"] == [
        dict(device=None, method="unifi", state="method_not_recorded", reason=None),
        dict(device=None, method="wireless", state="method_not_recorded", reason=None),
    ]


def test_a_method_without_a_recorder_never_makes_a_device_look_unlinked():
    """Nothing is claimed for single devices: the note is for the kind of link as a whole, and
    a pair expected to have runs under that method is not reported as missing them."""
    result = as_of(at(30), [], [], recorded=METHODS - {"unifi"}, expected=[("ap1", "unifi")])
    assert states(result) == [(None, "unifi", "method_not_recorded")]


def test_every_method_is_recorded_unless_the_caller_says_otherwise():
    assert as_of(at(30), [], [])["unknown"] == []


def test_method_names():
    assert METHODS == {"neighbor", "unifi", "wireless", "operator", "vpn_target", "proxmox"}
    assert DECLARED == {"operator", "vpn_target"}
    assert DIRECTED == METHODS - {"neighbor"}


# ── order and bounds ─────────────────────────────────────────────────────────────────────────


def test_results_do_not_depend_on_the_order_of_the_rows():
    rows = [
        link("r2", "r1", seen=60),
        link("r1", "r3", seen=60),
        link("r1", "r2", method="operator"),
        link("r1", "r2", seen=60, a_port="ether9"),
        link("r1", "r2", seen=60),
    ]
    runs = [period("r1", 0, 60), period("r2", 0, 30), period("r2", 45, 60, ok=False)]
    forward = as_of(at(50), rows, runs)
    assert as_of(at(50), rows[::-1], runs[::-1]) == forward
    assert [(r["method"], r["a_device"], r["b_device"], r["a_port"]) for r in forward["links"]] == [
        ("neighbor", "r1", "r2", "ether1"),
        ("neighbor", "r1", "r2", "ether9"),
        ("neighbor", "r1", "r3", "ether1"),
        ("neighbor", "r2", "r1", "ether1"),
        ("operator", "r1", "r2", "ether1"),
    ]


def test_ports_that_are_absent_sort_without_error():
    rows = [link("r1", "r2", seen=60, a_port=None, b_port=None), link("r1", "r2", seen=60)]
    assert len(as_of(at(30), rows, [period("r1", 0, 60)])["links"]) == 2


# ── compare ──────────────────────────────────────────────────────────────────────────────────

EMPTY = dict(added=[], removed=[], changed=[], uncertain=[])
RUNS = [period("r1", 0, 600)]


def view(minute, rows, runs=RUNS, **more):
    return as_of(at(minute), rows, runs, **more)


def test_the_same_network_twice_has_no_difference():
    rows = [link("r1", "r2", seen=600)]
    assert compare(view(100, rows), view(200, rows)) == EMPTY


def test_a_new_link_is_added_and_a_closed_one_is_removed():
    old, new = link("r1", "r2", start=0, stop=200, seen=170), link("r1", "r3", start=150, seen=600)
    result = compare(view(100, [old, new]), view(300, [old, new]))
    assert [r["id"] for r in result["added"]] == [new["id"]]
    assert [r["id"] for r in result["removed"]] == [old["id"]]
    assert (result["changed"], result["uncertain"]) == ([], [])


def test_a_moved_port_is_one_change_not_a_removal_and_an_addition():
    old = link("r1", "r2", start=0, stop=200, seen=170, a_port="ether1")
    new = link("r1", "r2", start=200, seen=600, a_port="ether7")
    result = compare(view(100, [old, new]), view(300, [old, new]))
    assert (result["added"], result["removed"], result["uncertain"]) == ([], [], [])
    (change,) = result["changed"]
    assert [r["a_port"] for r in change["before"]] == ["ether1"]
    assert [r["a_port"] for r in change["after"]] == ["ether7"]


def test_one_of_two_parallel_links_going_is_a_change_between_those_ends():
    first = link("r1", "r2", seen=600, a_port="ether1")
    second = link("r1", "r2", stop=200, seen=170, a_port="ether2")
    (change,) = compare(view(100, [first, second]), view(300, [first, second]))["changed"]
    assert [r["a_port"] for r in change["before"]] == ["ether1", "ether2"]
    assert [r["a_port"] for r in change["after"]] == ["ether1"]


def test_failed_discovery_for_an_hour_removes_nothing():
    rows = [link("r1", "r2", seen=60)]
    runs = [period("r1", 0, 60), period("r1", 75, 135, ok=False), period("r1", 150, 600)]
    assert compare(view(30, rows, runs), view(100, rows, runs)) == EMPTY


def test_a_link_first_seen_after_history_began_is_uncertain_against_a_time_before_it():
    """Before the first run nothing was recorded, so the link cannot be called new."""
    rows = [link("r1", "r2", start=0, seen=600)]
    result = compare(view(-60, rows), view(100, rows))
    assert result["added"] == []
    (entry,) = result["uncertain"]
    assert (entry["change"], entry["why"]) == ("added", ["not_recorded"])
    assert (entry["before"], [r["id"] for r in entry["after"]]) == ([], [rows[0]["id"]])


def test_a_removal_seen_from_a_time_of_failed_discovery_is_uncertain():
    """Absent while discovery was failing is not evidence of absence."""
    gone = link("r1", "r2", start=0, stop=50, seen=30)
    runs = [period("r1", 0, 60), period("r1", 75, 135, ok=False)]
    result = compare(view(10, [gone], runs), view(100, [gone], runs))
    assert result["removed"] == []
    (entry,) = result["uncertain"]
    assert (entry["change"], entry["why"]) == ("removed", ["failed"])


def test_a_difference_that_involves_a_last_known_link_is_uncertain():
    stale = link("r1", "r2", stop=400, seen=60)
    result = compare(view(200, [stale]), view(500, [stale]))
    assert result["removed"] == []
    (entry,) = result["uncertain"]
    assert (entry["change"], entry["why"]) == ("removed", ["last_known"])


def test_a_difference_across_expired_run_records_is_uncertain_and_says_why():
    rows = [link("r1", "r2", start=0, stop=5000, seen=4900)]
    runs = [period("r1", 0, 60), period("r1", 8000, 9000)]
    before = view(4000, rows, runs, kept_since=at(7000))
    after = view(8500, rows, runs, kept_since=at(7000))
    (entry,) = compare(before, after)["uncertain"]
    assert (entry["change"], entry["why"]) == ("removed", ["expired"])


def test_a_moved_port_with_one_side_unconfirmed_is_uncertain():
    old = link("r1", "r2", start=0, stop=200, seen=60, a_port="ether1")
    new = link("r1", "r2", start=200, seen=600, a_port="ether7")
    result = compare(view(150, [old, new]), view(300, [old, new]))
    assert result["changed"] == []
    (entry,) = result["uncertain"]
    assert (entry["change"], entry["why"]) == ("changed", ["last_known"])


def test_a_kind_of_link_that_is_not_recorded_on_one_side_makes_its_differences_uncertain():
    rows = [link("ap1", "sw1", method="unifi", start=0, seen=600)]
    runs = [period("ap1", 0, 600, method="unifi")]
    before = as_of(at(100), [], runs, recorded=METHODS - {"unifi"})
    (entry,) = compare(before, view(100, rows, runs))["uncertain"]
    assert (entry["change"], entry["why"]) == ("added", ["method_not_recorded"])


def test_a_declared_link_changes_with_certainty():
    old = link("r1", "r2", method="operator", start=0, stop=200)
    new = link("r1", "r3", method="operator", start=200)
    result = compare(view(100, [old, new], []), view(300, [old, new], []))
    assert [r["b_device"] for r in result["removed"]] == ["r2"]
    assert [r["b_device"] for r in result["added"]] == ["r3"]
    assert result["uncertain"] == []


def test_trouble_on_another_device_or_method_does_not_cast_doubt():
    gone = link("r1", "r2", start=0, stop=200, seen=170)
    runs = [*RUNS, period("r3", 0, 600, ok=False), period("r1", 0, 600, ok=False, method="unifi")]
    result = compare(view(100, [gone], runs), view(300, [gone], runs))
    assert [r["id"] for r in result["removed"]] == [gone["id"]]
    assert result["uncertain"] == []


def test_a_far_end_that_is_not_a_managed_device_is_matched_by_what_it_called_itself():
    def far(name, port, start, stop=None, seen=600):
        row = link("r1", None, start=start, stop=stop, seen=seen, a_port=port)
        return {**row, "b_identity": name}

    same = far("cabinet-switch", "ether1", 0)
    moved = [far("roof-switch", "ether2", 0, stop=200, seen=170), far("roof-switch", "ether3", 200)]
    result = compare(view(100, [same, *moved]), view(300, [same, *moved]))
    assert (result["added"], result["removed"]) == ([], [])
    (change,) = result["changed"]
    assert change["before"][0]["b_identity"] == "roof-switch"


def test_a_replaced_device_at_the_same_place_is_a_different_device():
    """The far end has a new id, so the old link is removed and a new one is added."""
    old = link("r1", "old-router", start=0, stop=200, seen=170)
    new = link("r1", "new-router", start=200, seen=600)
    result = compare(view(100, [old, new]), view(300, [old, new]))
    assert [r["b_device"] for r in result["removed"]] == ["old-router"]
    assert [r["b_device"] for r in result["added"]] == ["new-router"]
    assert result["changed"] == []


def test_the_same_ends_under_two_methods_are_two_links():
    rows = [link("r1", "r2", seen=600), link("r1", "r2", method="operator", start=200)]
    result = compare(view(100, rows), view(300, rows))
    assert [r["method"] for r in result["added"]] == ["operator"]
    assert result["changed"] == []


def test_compare_is_ordered_and_swapping_the_sides_swaps_added_and_removed():
    rows = [
        link("r1", "r2", start=0, stop=200, seen=170),
        link("r1", "r3", start=200, seen=600),
        link("r1", "r4", start=200, seen=600),
        link("r1", "r5", start=0, stop=200, seen=170, method="operator"),
    ]
    forward = compare(view(100, rows), view(300, rows))
    back = compare(view(300, rows), view(100, rows))
    assert [r["b_device"] for r in forward["added"]] == ["r3", "r4"]
    assert [r["b_device"] for r in forward["removed"]] == ["r2", "r5"]
    assert (back["added"], back["removed"]) == (forward["removed"], forward["added"])


def test_compare_leaves_its_inputs_alone():
    rows = [link("r1", "r2", start=0, stop=200, seen=170), link("r1", "r3", start=200, seen=600)]
    before, after = view(100, rows), view(300, rows)
    kept = copy.deepcopy((before, after))
    compare(before, after)
    assert (before, after) == kept


# ── purity ───────────────────────────────────────────────────────────────────────────────────


def test_the_module_imports_nothing_but_the_standard_library_and_reads_no_clock():
    tree = ast.parse(inspect.getsource(topology_at))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    assert names <= {"datetime"}
    source = inspect.getsource(topology_at)
    assert ".now(" not in source and "utcnow" not in source and "time.time" not in source
