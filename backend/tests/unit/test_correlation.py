"""Likely upstream cause as a pure function: one named case for each numbered rule.

Device, link, check, event and vantage ids are opaque. Nothing here reads a name or an address.
"""

import ast
import copy
import inspect
import random
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import correlation
from app.services.correlation import (
    LEVELS,
    MAX_DEPENDENTS,
    MAX_EVIDENCE,
    RULE_VERSION,
    correlate,
)

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
NOW = T0 + timedelta(minutes=10)
KEYS = {
    "root",
    "kind",
    "level",
    "members",
    "evidence_for",
    "evidence_against",
    "missing",
    "rule_version",
    "planned",
    "paths",
}


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def alert(id, device, minutes=0, metric="offline", held=None):
    """`held` is the minute a maintenance window that covers the alert ends."""
    until = None if held is None else at(held)
    return dict(id=id, device_id=device, metric=metric, fired_at=at(minutes), held_until=until)


def link(child, parent, method="operator", confidence=None, port=None, a_port=None, seen=None):
    """A stored link as topology_at.as_of returns it: b_device is upstream for directed methods."""
    declared = method in ("operator", "vpn_target")
    return dict(
        id=f"{child}>{parent}:{method}",
        a_device=child,
        b_device=parent,
        b_identity=None,
        a_port=a_port,
        b_port=port,
        last_confirmed=None if seen is None else at(seen),
        method=method,
        confidence=confidence or ("declared" if declared else "confirmed"),
    )


def sample(device, minutes, up=True, interval=60):
    return dict(device_id=device, at=at(minutes), up=up, interval_s=interval)


def seen(*devices, minutes=-1):
    """Each device was polled before the trouble, so it has history and a polling interval."""
    return [sample(d, minutes) for d in devices]


def run(alerts=(), links=(), health=(), checks=(), events=(), vantages=(), now=NOW):
    return correlate(
        now, list(alerts), list(links), list(health), list(checks), list(events), list(vantages)
    )


def only(groups, kind):
    found = [g for g in groups if g["kind"] == kind]
    assert len(found) == 1, groups
    return found[0]


def kinds(items):
    return [i["kind"] for i in items]


def outage(child_minutes=1, **parent_link):
    """A router that went offline, then two devices behind it."""
    return dict(
        alerts=[
            alert("a-root", "root", 0),
            alert("a-c1", "c1", child_minutes),
            alert("a-c2", "c2", child_minutes),
        ],
        links=[link("c1", "root", **parent_link), link("c2", "root", **parent_link)],
        health=seen("root", "c1", "c2"),
    )


# The shape of the answer


def test_no_alerts_no_groups():
    assert run() == []


def test_group_has_the_planned_fields_and_words_only():
    group = only(run(**outage()), "device")
    assert set(group) == KEYS
    assert group["rule_version"] == RULE_VERSION == 6
    assert LEVELS == ("likely", "possible", "unknown", "planned")
    assert group["level"] in LEVELS
    assert group["planned"] is None
    assert not any("score" in key or "percent" in key for key in group)


def test_tenant_scope_is_the_callers_job():
    assert list(inspect.signature(correlate).parameters) == [
        "now",
        "alerts",
        "links",
        "health",
        "checks",
        "events",
        "vantages",
    ]
    tree = ast.parse(inspect.getsource(correlation))
    modules = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
        )
    }
    assert modules == {"bisect", "collections", "datetime"}
    assert "datetime.now" not in inspect.getsource(correlation)


def test_inputs_are_not_changed():
    given = outage()
    before = copy.deepcopy(given)
    run(**given)
    assert given == before


def test_every_alert_lands_in_exactly_one_group():
    given = outage()
    given["alerts"] += [alert("a-cpu", "c1", 2, "cpu_load"), alert("a-far", "elsewhere", 3)]
    members = [m for g in run(**given) for m in g["members"]]
    assert sorted(members) == sorted(a["id"] for a in given["alerts"])


# Rule 1: window


def test_rule1_window_is_five_minutes_plus_the_longest_polling_interval():
    inside = only(run(**outage(child_minutes=5.9)), "device")
    assert inside["members"] == ["a-root", "a-c1", "a-c2"]
    groups = run(**outage(child_minutes=6.1))
    assert {g["kind"] for g in groups} == {"none"}


def test_rule1_slow_polling_widens_the_window():
    given = outage(child_minutes=9)
    given["health"] = [sample("root", -1, interval=300), *seen("c1", "c2")]
    assert only(run(**given), "device")["members"] == ["a-root", "a-c1", "a-c2"]


def test_rule1_unknown_interval_adds_nothing_to_the_window():
    given = outage(child_minutes=5.5)
    given["health"] = []
    assert {g["kind"] for g in run(**given)} == {"none"}
    given = outage(child_minutes=4.5)
    given["health"] = []
    assert only(run(**given), "device")["members"] == ["a-root", "a-c1", "a-c2"]


def test_late_child_is_its_own_group():
    given = outage()
    given["alerts"][2] = alert("a-c2", "c2", 9)
    groups = run(**given)
    assert only(groups, "device")["members"] == ["a-root", "a-c1"]
    late = only(groups, "none")
    assert (late["members"], late["level"], late["root"]) == (["a-c2"], "unknown", None)


# Rule 2: the place that watches comes first


def agent(devices, heartbeat=-3, gaps=(), id="agent-1", **more):
    return more | dict(
        id=id,
        devices=list(devices),
        heartbeat_at=None if heartbeat is None else at(heartbeat),
        gaps=list(gaps),
    )


def forty():
    devices = [f"r{n:02}" for n in range(40)]
    return devices, [alert(f"a-{d}", d, 1) for d in devices]


def test_rule2_lost_vantage_is_blamed_not_forty_routers():
    devices, alerts = forty()
    links = [link(d, "r00") for d in devices[1:]]
    groups = run(alerts, links, seen(*devices, minutes=-5), vantages=[agent(devices)])
    assert len(groups) == 1
    group = groups[0]
    assert (group["kind"], group["root"], group["level"]) == ("vantage", "agent-1", "likely")
    assert len(group["members"]) == 40
    assert kinds(group["evidence_for"]) == ["no_heartbeat"]


def test_rule2_vantage_that_never_reported_has_no_heartbeat():
    devices, alerts = forty()
    group = only(run(alerts, vantages=[agent(devices, heartbeat=None)]), "vantage")
    assert group["evidence_for"] == [dict(kind="no_heartbeat", id="agent-1", at=None)]


def test_rule2_lost_vantage_is_named_as_missing_as_well_as_evidence():
    devices, alerts = forty()
    group = only(run(alerts, vantages=[agent(devices)]), "vantage")
    assert group["missing"] == [dict(kind="silent_vantage", id="agent-1", at=at(-3))]
    gap = dict(start=at(0), stop=at(4))
    group = only(run(alerts, vantages=[agent(devices, heartbeat=9.9, gaps=[gap])]), "vantage")
    assert group["missing"] == [dict(kind="vantage_gap", id="agent-1", at=at(0))]


def test_rule2_recorded_gap_counts_even_after_the_vantage_returned():
    devices, alerts = forty()
    gap = dict(start=at(0), stop=at(4))
    group = only(run(alerts, vantages=[agent(devices, heartbeat=9.9, gaps=[gap])]), "vantage")
    assert group["evidence_for"] == [dict(kind="vantage_gap", id="agent-1", at=at(0))]


def test_rule2_live_vantage_is_not_blamed():
    devices, alerts = forty()
    links = [link(d, "r00") for d in devices[1:]]
    groups = run(alerts, links, vantages=[agent(devices, heartbeat=9.9)])
    assert only(groups, "device")["root"] == "r00"


def test_rule2_vantage_heard_within_ninety_seconds_is_not_silent():
    alerts = [alert("a", "r1", 9.95)]
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=9.9)])] == ["none"]
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=8.6)])] == ["none"]
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=8.4)])] == ["vantage"]


def test_rule2_each_vantage_says_how_long_it_may_stay_silent():
    """An agent that reports every five minutes is not lost after two."""
    alerts = [alert("a", "r1", 9.95)]
    slow = dict(max_silence_s=900)
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=8, **slow)])] == [
        "none"
    ]
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=-4, **slow)])] == [
        "none"
    ]
    alerts = [alert("a", "r1", -5.5)]
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=-6, **slow)])] == [
        "vantage"
    ]
    quick = dict(max_silence_s=30)
    alerts = [alert("a", "r1", 9.95)]
    assert [g["kind"] for g in run(alerts, vantages=[agent(["r1"], heartbeat=9.4, **quick)])] == [
        "vantage"
    ]


def test_rule2_device_an_agent_cannot_reach_is_failing_and_the_agents_own_alerts_are_not():
    reach = "agent:agent-1:snmp:"
    given = dict(
        alerts=[
            alert("a-r1", "r1", 1, reach + "r1"),
            alert("a-r2", "r2", 1, reach + "r2"),
            alert("a-lost", "r1", 2, "agent:agent-1:offline"),
            alert("a-web", "r1", 1, "agent:agent-1:check:web"),
        ],
        vantages=[agent(["r1", "r2"])],
    )
    groups = run(**given)
    group = only(groups, "vantage")
    assert group["members"] == ["a-r1", "a-r2", "a-lost"]
    assert group["evidence_for"] == [
        dict(kind="no_heartbeat", id="agent-1", at=at(-3)),
        dict(kind="agent_offline", id="a-lost", at=at(2)),
    ]
    assert group["level"] == "likely"
    assert [g["members"] for g in groups if g["kind"] == "none"] == [["a-web"]]


def lost_agent(metric="agent:agent-1:offline", **more):
    """An agent that reported two devices unreachable, then was itself reported lost."""
    reach = "agent:agent-1:snmp:"
    return (
        dict(
            alerts=[
                alert("a-r1", "r1", 1, reach + "r1"),
                alert("a-r2", "r2", 1, reach + "r2"),
                alert("a-lost", "r1", 5, metric),
            ],
            vantages=[agent(["r1", "r2"], heartbeat=3)],
        )
        | more
    )


def test_rule2_agents_own_offline_alert_is_evidence_that_the_agent_is_lost():
    groups = run(**lost_agent())
    (group,) = groups
    assert (group["kind"], group["root"]) == ("vantage", "agent-1")
    assert group["members"] == ["a-r1", "a-r2", "a-lost"]
    assert group["evidence_for"] == [dict(kind="agent_offline", id="a-lost", at=at(5))]
    assert group["missing"] == [dict(kind="silent_vantage", id="agent-1", at=at(5))]


def test_rule2_agent_lost_only_after_it_reported_the_failures_is_possible_not_likely():
    assert run(**lost_agent())[0]["level"] == "possible"


@pytest.mark.parametrize(
    "metric",
    [
        "agent:agent-2:offline",
        "agent:agent-1:offline:x",
        "agent:agent-1:check:offline",
        "other:agent-1:offline",
        "agent:agent-1:down",
    ],
)
def test_rule2_offline_alert_that_is_not_this_agents_proves_nothing(metric):
    groups = run(**lost_agent(metric))
    assert [(g["kind"], g["members"]) for g in groups] == [
        ("none", ["a-r1"]),
        ("none", ["a-r2"]),
        ("none", ["a-lost"]),
    ]


def test_rule2_lost_agent_beside_a_second_vantage_is_named_as_missing_and_its_alert_stays_alone():
    given = lost_agent()
    given["vantages"].append(agent(["r1", "r2"], heartbeat=9.9, id="poller"))
    groups = run(**given)
    assert [(g["kind"], g["members"]) for g in groups] == [
        ("none", ["a-r1"]),
        ("none", ["a-r2"]),
        ("none", ["a-lost"]),
    ]
    assert dict(kind="silent_vantage", id="agent-1", at=at(5)) in groups[0]["missing"]
    assert groups[2]["missing"] == []


def test_rule4_device_an_agent_cannot_reach_is_failure_evidence_for_a_parent():
    alerts = [alert("a-edge", "edge", 0, "agent:agent-1:snmp:edge"), alert("a-cpe", "cpe", 1)]
    group = only(run(alerts, [link("cpe", "edge")], seen("cpe", "edge")), "device")
    assert (group["root"], group["level"]) == ("edge", "likely")
    assert group["evidence_for"] == [dict(kind="agent_unreachable", id="a-edge", at=at(0))]


# One vantage only, alive, and nothing it watches answers: its own path is not verified


def watched(*devices, also=(), **given):
    """One live vantage that observed the failures on `devices` and also samples `also`."""
    one = agent(list(devices), heartbeat=9.9, id="v0", watches=[*devices, *also])
    return outage() | dict(vantages=[one]) | given


LINE = dict(kind="vantage_path_not_verified", id="v0", at=None)
ALL = ("root", "c1", "c2")


def test_sole_live_vantage_with_nothing_it_watches_answering_caps_the_group_at_possible():
    group = only(run(**watched(*ALL, also=["spare"])), "device")
    assert (group["root"], group["level"], group["missing"]) == ("root", "possible", [LINE])
    assert group["evidence_against"] == []


@pytest.mark.parametrize(("minutes", "level", "missing"), [(0, "likely", []), (4, "likely", [])])
def test_one_good_sample_from_anything_that_vantage_watches_removes_the_line_and_the_cap(
    minutes, level, missing
):
    given = watched(*ALL, also=["spare"])
    given["health"].append(sample("spare", minutes))
    group = only(run(**given), "device")
    assert (group["level"], group["missing"]) == (level, missing)


def test_sample_from_before_the_groups_earliest_failure_evidence_is_not_a_good_sample():
    given = watched(*ALL, also=["spare"])
    given["health"].append(sample("spare", -0.1))
    assert only(run(**given), "device")["missing"] == [LINE]


def test_sample_that_says_down_is_not_a_good_sample():
    given = watched(*ALL, also=["spare"])
    given["health"].append(sample("spare", 2, up=False))
    assert only(run(**given), "device")["missing"] == [LINE]


def test_vantage_that_lists_only_the_devices_it_saw_fail_watches_just_those():
    given = outage() | dict(vantages=[agent(list(ALL), heartbeat=9.9, id="v0")])
    assert only(run(**given), "device")["missing"] == [LINE]
    given["health"].append(sample("spare", 2))
    assert only(run(**given), "device")["missing"] == [LINE]


def test_another_vantages_healthy_devices_do_not_count_for_this_one():
    given = watched(*ALL)
    given["vantages"].append(agent([], heartbeat=9.9, id="v1", watches=["spare"]))
    given["health"].append(sample("spare", 2))
    group = only(run(**given), "device")
    assert (group["level"], group["missing"]) == ("possible", [LINE])


def test_two_vantages_observing_the_failing_devices_means_the_condition_does_not_apply():
    given = watched(*ALL)
    given["vantages"].append(agent(["c2"], heartbeat=9.9, id="v1"))
    group = only(run(**given), "device")
    assert (group["level"], group["missing"]) == ("likely", [])


def test_failing_devices_each_seen_by_a_different_single_vantage_are_two_vantages():
    given = watched("root")
    given["vantages"].append(agent(["c1", "c2"], heartbeat=9.9, id="v1"))
    group = only(run(**given), "device")
    assert (group["level"], group["missing"]) == ("likely", [])


def test_result_from_another_vantage_at_the_moment_the_failure_began_is_in_the_window():
    given = watched(*ALL, checks=[verdict("k1", "c1", failing=["agent-9"], minutes=0)])
    assert only(run(**given), "device")["missing"] == []


def test_the_good_sample_is_measured_from_the_groups_earliest_failure_not_the_roots():
    given = watched(*ALL, also=["spare"])
    given["alerts"][0] = alert("a-root", "root", 3)
    given["health"].append(sample("spare", 2))
    group = only(run(**given), "device")
    assert group["root"] == "root"
    assert LINE not in group["missing"]


def test_failing_device_nobody_is_recorded_as_observing_means_the_condition_does_not_apply():
    group = only(run(**watched("root", "c1")), "device")
    assert (group["level"], group["missing"]) == ("likely", [])


@pytest.mark.parametrize("state", ["passing", "failing"])
def test_result_from_another_vantage_about_a_member_means_the_condition_does_not_apply(state):
    given = watched(*ALL, checks=[verdict("k1", "c1", minutes=2, **{state: ["agent-9"]})])
    group = only(run(**given), "device")
    assert (group["level"], group["missing"]) == ("likely", [])


@pytest.mark.parametrize(
    "check",
    [
        dict(passing=["agent-9"], minutes=-3),
        dict(failing=["agent-9"], minutes=-0.1),
        dict(failing=["agent-9"], minutes=12),
        dict(failing=["v0"], minutes=2),
    ],
)
def test_result_outside_the_window_or_from_the_same_vantage_leaves_the_condition(check):
    given = watched(*ALL, checks=[verdict("k1", "c1", **check)])
    assert LINE in only(run(**given), "device")["missing"]


def test_result_from_another_vantage_about_a_device_outside_the_group_leaves_the_condition():
    given = watched(*ALL, checks=[verdict("k1", "elsewhere", failing=["agent-9"], minutes=2)])
    assert LINE in only(run(**given), "device")["missing"]


def test_healthy_watched_dependent_of_the_root_is_evidence_against_and_adds_no_line():
    given = watched(*ALL, also=["c3"])
    given["links"].append(link("c3", "root"))
    given["health"].append(sample("c3", 2))
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="c3", at=at(2))]
    assert (group["level"], group["missing"]) == ("possible", [])


def test_the_line_never_changes_kind_or_root():
    given = family(2, 2, port="ether5")
    given["vantages"] = [agent(["c0", "c1"], heartbeat=9.9, id="v0")]
    group = only(run(**given), "link")
    assert group["root"] == dict(device="sw", port="ether5")
    assert LINE in group["missing"]
    given = outage() | dict(vantages=[agent(list(ALL), heartbeat=9.9, id="v0")])
    group = only(run(**given), "device")
    assert (group["root"], group["members"]) == ("root", ["a-root", "a-c1", "a-c2"])


# Where the vantage's other devices are not recorded, the line says that and nothing more


UNRECORDED = dict(kind="vantage_watch_not_recorded", id="v0", at=None)


def unrecorded(**given):
    """One live vantage that saw every failure, and no record of what else it watches."""
    one = agent(list(ALL), heartbeat=9.9, id="v0", samples_recorded=False)
    return outage() | dict(vantages=[one]) | given


def test_vantage_whose_samples_are_not_recorded_says_so_and_the_group_stays_possible():
    group = only(run(**unrecorded()), "device")
    assert (group["root"], group["level"], group["missing"]) == ("root", "possible", [UNRECORDED])


@pytest.mark.parametrize("recorded", [True, None])
def test_vantage_whose_samples_are_recorded_keeps_the_usual_line(recorded):
    given = unrecorded()
    given["vantages"][0]["samples_recorded"] = recorded
    if recorded is None:
        del given["vantages"][0]["samples_recorded"]
    assert only(run(**given), "device")["missing"] == [LINE]


def test_failing_device_that_itself_answered_since_the_start_removes_that_line_and_the_cap():
    given = unrecorded()
    given["health"].append(sample("c1", 2))
    group = only(run(**given), "device")
    assert (group["level"], group["missing"]) == ("likely", [])


def test_result_from_another_vantage_removes_the_not_recorded_line_too():
    given = unrecorded(checks=[verdict("k1", "c1", failing=["agent-9"], minutes=2)])
    assert only(run(**given), "device")["missing"] == []


def test_lone_failure_behind_a_vantage_whose_samples_are_not_recorded_says_so():
    given = dict(vantages=[agent(["r1"], heartbeat=9.9, id="v0", samples_recorded=False)])
    (group,) = run([alert("a", "r1", 1)], health=seen("r1"), **given)
    assert kinds(group["missing"]) == ["no_upstream_link", "vantage_watch_not_recorded"]


def test_parent_named_without_a_failure_of_its_own_needs_no_watcher_for_the_line():
    given = family(2, 2)
    given["vantages"] = [agent(["c0", "c1"], heartbeat=9.9, id="v0")]
    group = only(run(**given), "device")
    assert (group["root"], group["level"]) == ("sw", "possible")
    assert LINE in group["missing"]


def test_lone_failure_seen_only_by_a_vantage_with_nothing_answering_says_it_too():
    alerts = [alert("a", "r1", 1), alert("b", "r1", 2, "cpu")]
    given = dict(health=seen("r1"), vantages=[agent(["r1"], heartbeat=9.9, id="v0")])
    failure, other = run(alerts, **given)
    assert kinds(failure["missing"]) == ["no_upstream_link", "vantage_path_not_verified"]
    assert other["missing"] == []
    given["vantages"][0]["watches"] = ["r1", "r2"]
    given["health"].append(sample("r2", 1))
    assert kinds(run(alerts, **given)[0]["missing"]) == ["no_upstream_link"]


def test_rule2_alert_raised_while_the_vantage_still_reported_is_not_its_fault():
    groups = run([alert("a", "r1", 1)], vantages=[agent(["r1"], heartbeat=3)])
    assert [g["kind"] for g in groups] == ["none"]
    assert kinds(groups[0]["missing"]) == [
        "no_history",
        "no_upstream_link",
        "vantage_path_not_verified",
    ]


def test_rule2_second_vantage_means_the_device_is_judged_by_topology():
    given = outage()
    given["vantages"] = [
        agent(["root", "c1", "c2"]),
        agent(["root", "c1", "c2"], heartbeat=9.9, id="poller"),
    ]
    group = only(run(**given), "device")
    assert group["root"] == "root"
    assert dict(kind="silent_vantage", id="agent-1", at=at(-3)) in group["missing"]


def test_rule2_stops_only_for_the_alerts_behind_the_lost_vantage():
    given = outage()
    given["alerts"] += [alert("a-x", "x", 1), alert("a-y", "y", 1)]
    given["vantages"] = [agent(["x", "y"])]
    groups = run(**given)
    assert only(groups, "vantage")["members"] == ["a-x", "a-y"]
    assert only(groups, "device")["members"] == ["a-root", "a-c1", "a-c2"]


def test_rule2_device_answering_after_its_alert_conflicts_with_a_lost_vantage():
    group = only(
        run([alert("a", "r1", 1)], health=[sample("r1", 5)], vantages=[agent(["r1"])]), "vantage"
    )
    assert group["level"] == "possible"
    assert group["evidence_against"] == [dict(kind="health_up", id="r1", at=at(5))]


# Rule 3: which link is the way up


def test_rule3_declared_link_wins_over_a_confirmed_discovered_one():
    given = outage()
    given["alerts"].append(alert("a-other", "other", 0))
    given["links"] += [link("c1", "other", method="unifi"), link("c2", "other", "unifi")]
    groups = run(**given)
    assert only(groups, "device")["root"] == "root"
    assert only(groups, "none")["members"] == ["a-other"]


def test_rule3_confirmed_link_wins_over_a_last_known_one():
    given = outage(method="unifi")
    given["alerts"].append(alert("a-other", "other", 0))
    given["links"] += [
        link("c1", "other", "wireless", "last_known"),
        link("c2", "other", "wireless", "last_known"),
    ]
    group = only(run(**given), "device")
    assert (group["root"], group["level"]) == ("root", "likely")


def test_rule3_link_that_was_not_recorded_is_never_followed():
    given = outage(method="unifi", confidence="not_recorded")
    groups = run(**given)
    assert {g["kind"] for g in groups} == {"none"}
    missing = next(g for g in groups if g["members"] == ["a-c1"])["missing"]
    assert dict(kind="link_not_recorded", id="c1>root:unifi", at=None) in missing
    assert dict(kind="no_upstream_link", id="c1", at=None) in missing


def test_rule3_equal_links_choose_the_same_parent_every_time():
    alerts = [alert("a-c", "c", 1), alert("a-p1", "p1", 0), alert("a-p2", "p2", 0)]
    links = [link("c", "p2", "unifi"), link("c", "p1", "unifi")]
    for order in (links, links[::-1]):
        assert only(run(alerts, order), "device")["root"] == "p1"


# Rule 4: the highest failing ancestor


def test_rule4_walks_up_to_the_highest_failing_ancestor():
    alerts = [alert(f"a-{d}", d, n) for n, d in enumerate(["core", "dist", "edge", "cpe"])]
    links = [link("cpe", "edge"), link("edge", "dist"), link("dist", "core"), link("core", "isp")]
    group = only(run(alerts, links, seen("core", "dist", "edge", "cpe", "isp")), "device")
    assert (group["root"], group["level"]) == ("core", "likely")
    assert group["members"] == ["a-core", "a-dist", "a-edge", "a-cpe"]


def test_rule4_stops_below_a_parent_with_no_failure_of_its_own():
    alerts = [alert("a-edge", "edge", 0), alert("a-cpe", "cpe", 1)]
    links = [link("cpe", "edge"), link("edge", "core")]
    assert only(run(alerts, links, seen("core", "edge", "cpe")), "device")["root"] == "edge"


def test_rule4_failed_check_on_the_parent_is_failure_evidence():
    alerts = [alert("a-edge", "edge", 0, "check:k1"), alert("a-cpe", "cpe", 1)]
    group = only(run(alerts, [link("cpe", "edge")], seen("cpe")), "device")
    assert group["root"] == "edge"
    assert group["evidence_for"] == [dict(kind="check_failed", id="a-edge", at=at(0))]


def test_cycle_ends_and_is_never_likely():
    alerts = [alert("a-a", "a", 0), alert("a-b", "b", 0), alert("a-c", "c", 0)]
    links = [link("a", "b"), link("b", "c"), link("c", "a")]
    groups = run(alerts, links, seen("a", "b", "c"))
    assert len(groups) == 1
    group = groups[0]
    assert (group["kind"], group["level"]) == ("device", "possible")
    assert sorted(group["members"]) == ["a-a", "a-b", "a-c"]
    assert "link_loop" in kinds(group["missing"])
    assert groups == run(alerts[::-1], links[::-1], seen("c", "b", "a"))


def test_cycle_among_healthy_dependents_ends():
    given = outage()
    given["links"] += [link("h1", "root"), link("root", "h1")]
    given["health"].append(sample("h1", 4))
    group = only(run(**given), "device")
    assert group["root"] == "root"
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="h1", at=at(4))]


def test_device_linked_to_itself_has_no_parent():
    groups = run([alert("a", "r1", 0)], [link("r1", "r1")])
    assert [(g["kind"], g["level"]) for g in groups] == [("none", "unknown")]
    assert kinds(groups[0]["missing"]) == ["no_history", "no_upstream_link"]


# Rule 5: children fail, the parent says nothing


def family(failing, known, port=None, ports=None):
    names = [f"c{n}" for n in range(known)]
    return dict(
        alerts=[alert(f"a-{d}", d, 1) for d in names[:failing]],
        links=[link(d, "sw", port=(ports or {}).get(d, port)) for d in names],
        health=seen(*names),
    )


def test_rule5_two_children_and_half_of_the_known_children_point_at_the_parent():
    group = only(run(**family(2, 4)), "device")
    assert (group["root"], group["level"]) == ("sw", "possible")
    assert group["members"] == ["a-c0", "a-c1"]
    assert group["evidence_for"] == []


@pytest.mark.parametrize(("failing", "known"), [(1, 1), (1, 2), (2, 5), (3, 7)])
def test_rule5_too_few_children_are_separate_and_unknown(failing, known):
    groups = run(**family(failing, known))
    assert [(g["kind"], g["level"], g["root"]) for g in groups] == [("none", "unknown", None)] * (
        failing
    )


def test_rule5_children_on_one_port_point_at_their_shared_link():
    group = only(run(**family(2, 4, ports=dict(c0="ether5", c1="ether5", c2="ether2"))), "link")
    assert group["root"] == dict(device="sw", port="ether5")
    assert group["level"] == "possible"


def test_rule5_children_on_different_ports_point_at_the_parent():
    group = only(run(**family(2, 2, ports=dict(c0="ether5", c1="ether6"))), "device")
    assert group["root"] == "sw"


def test_rule5_children_far_apart_in_time_are_not_one_cause():
    given = family(2, 2)
    given["alerts"][1] = alert("a-c1", "c1", 9)
    assert {g["kind"] for g in run(**given)} == {"none"}


def test_rule5_old_alert_on_one_child_does_not_hide_a_later_shared_failure():
    given = family(4, 4)
    given["alerts"][0] = alert("a-c0", "c0", -600)
    groups = run(**given)
    assert only(groups, "device")["members"] == ["a-c1", "a-c2", "a-c3"]
    assert only(groups, "none")["members"] == ["a-c0"]


def test_rule5_parent_gathers_the_devices_behind_its_children():
    given = family(2, 2)
    given["alerts"].append(alert("a-leaf", "leaf", 2))
    given["links"].append(link("leaf", "c0"))
    assert only(run(**given), "device")["members"] == ["a-c0", "a-c1", "a-leaf"]


# A port down on the parent's side: a cut cable or the child itself, unless the child is seen alive


def cable(**given):
    """One device behind ether5 of a switch that still answers and saw that port go down."""
    return (
        dict(
            alerts=[alert("a-cpe", "cpe", 1)],
            links=[link("cpe", "sw", port="ether5"), link("other", "sw", port="ether2")],
            health=seen("cpe", "sw"),
            events=[dict(id="e1", device_id="sw", port="ether5", kind="link_down", at=at(0.5))],
        )
        | given
    )


def test_port_down_with_the_child_silent_names_the_child_and_says_cable_or_device():
    groups = run(**cable())
    assert groups == [
        dict(
            root="cpe",
            kind="device",
            level="likely",
            members=["a-cpe"],
            evidence_for=[
                dict(kind="link_down", id="e1", at=at(0.5)),
                dict(kind="offline", id="a-cpe", at=at(1)),
            ],
            evidence_against=[],
            missing=[dict(kind="cable_or_device_not_distinguished", id="cpe", at=None)],
            rule_version=6,
            planned=None,
            paths=[dict(device="cpe", links=[], more=0)],
        )
    ]


def test_port_down_never_names_the_parent_that_still_answers():
    given = cable()
    given["health"].append(sample("sw", 4))
    for group in run(**given):
        assert group["root"] not in ("sw", dict(device="sw", port="ether5"))
        assert group["evidence_against"] == []


def test_port_down_with_the_child_and_all_behind_it_silent_gathers_them_under_the_child():
    given = cable()
    given["alerts"].append(alert("a-leaf", "leaf", 2))
    given["links"].append(link("leaf", "cpe"))
    given["health"] += seen("leaf")
    (group,) = run(**given)
    assert (group["kind"], group["root"], group["level"]) == ("device", "cpe", "likely")
    assert group["members"] == ["a-cpe", "a-leaf"]
    assert kinds(group["missing"]) == ["cable_or_device_not_distinguished"]


def test_port_down_with_the_child_passing_a_check_from_elsewhere_is_the_link():
    given = cable(checks=[verdict("k1", "cpe", passing=["agent-9", "agent-8"], minutes=2)])
    (group,) = run(**given)
    assert (group["kind"], group["root"]) == ("link", dict(device="sw", port="ether5"))
    assert group["level"] == "likely"
    assert group["evidence_for"] == [
        dict(kind="link_down", id="e1", at=at(0.5)),
        dict(kind="check_passing", id="k1", at=at(2), place="agent-8"),
        dict(kind="check_passing", id="k1", at=at(2), place="agent-9"),
    ]
    assert group["evidence_against"] == []
    assert group["missing"] == []


def test_port_down_with_the_child_answering_by_another_path_is_the_link():
    given = cable()
    given["health"].append(sample("cpe", 2))
    (group,) = run(**given)
    assert (group["kind"], group["level"]) == ("link", "likely")
    assert group["evidence_for"] == [
        dict(kind="link_down", id="e1", at=at(0.5)),
        dict(kind="health_up", id="cpe", at=at(2)),
    ]
    assert group["missing"] == []


def test_what_shows_one_of_two_children_alive_is_listed_and_nothing_from_the_silent_one():
    given = cable(
        checks=[
            verdict("k1", "cpe", passing=["agent-9"], minutes=0.2),
            verdict("k2", "cpe2", passing=["agent-9"], minutes=2),
        ]
    )
    given["alerts"].append(alert("a-cpe2", "cpe2", 1))
    given["links"].append(link("cpe2", "sw", port="ether5"))
    given["health"] += seen("cpe2")
    (group,) = run(**given)
    assert (group["kind"], group["missing"]) == ("link", [])
    assert [(e["kind"], e["id"]) for e in group["evidence_for"]] == [
        ("link_down", "e1"),
        ("check_passing", "k2"),
    ]


def test_port_that_went_down_again_after_the_child_last_answered_is_the_child_and_possible():
    """A flapping uplink: the answer between two drops does not show the child alive now."""
    given = cable()
    given["alerts"] = [alert("a-cpe", "cpe", 3.5)]
    given["events"].append(dict(id="e2", device_id="sw", port="ether5", kind="link_down", at=at(3)))
    given["health"].append(sample("cpe", 2))
    (group,) = run(**given)
    assert (group["kind"], group["root"], group["level"]) == ("device", "cpe", "possible")
    assert group["evidence_against"] == [dict(kind="health_up", id="cpe", at=at(2))]
    assert kinds(group["evidence_for"]) == ["link_down", "link_down", "offline"]
    assert kinds(group["missing"]) == ["cable_or_device_not_distinguished"]


@pytest.mark.parametrize("minutes", [0.2, 0.5, 12])
def test_check_that_passed_before_the_port_went_down_or_after_now_does_not_show_the_child_alive(
    minutes,
):
    given = cable(checks=[verdict("k1", "cpe", passing=["agent-9"], minutes=minutes)])
    (group,) = run(**given)
    assert (group["kind"], group["root"]) == ("device", "cpe")


def test_check_that_fails_from_elsewhere_after_the_port_went_down_does_not_show_the_child_alive():
    given = cable(checks=[verdict("k1", "cpe", failing=["agent-9"], minutes=2)])
    (group,) = run(**given)
    assert (group["kind"], group["root"]) == ("device", "cpe")
    assert kinds(group["evidence_for"]) == ["check_failing", "link_down", "offline"]


def test_root_whose_own_uplink_is_stale_is_still_likely():
    given = outage()
    given["links"].append(link("root", "core", "unifi", "last_known"))
    given["health"] += seen("core")
    group = only(run(**given), "device")
    assert (group["root"], group["level"], group["missing"]) == ("root", "likely", [])


def test_rule7_check_that_passed_at_the_moment_the_failure_began_is_fresh():
    given = outage()
    given["checks"] = [verdict("k1", "root", passing=["poller"], minutes=0)]
    group = only(run(**given), "device")
    assert kinds(group["evidence_against"]) == ["check_passing"]
    assert group["level"] == "possible"


def test_port_down_over_a_last_known_uplink_is_possible_and_names_the_stale_link():
    given = cable()
    given["links"][0] = link("cpe", "sw", "unifi", "last_known", port="ether5")
    (group,) = run(**given)
    assert (group["kind"], group["root"], group["level"]) == ("device", "cpe", "possible")
    assert kinds(group["missing"]) == ["cable_or_device_not_distinguished", "stale_link"]


def test_port_down_with_two_devices_behind_that_one_port_is_their_shared_link():
    given = cable()
    given["alerts"].append(alert("a-cpe2", "cpe2", 1))
    given["links"].append(link("cpe2", "sw", port="ether5"))
    given["health"] += seen("cpe2")
    (group,) = run(**given)
    assert (group["kind"], group["root"]) == ("link", dict(device="sw", port="ether5"))
    assert (group["level"], group["members"]) == ("likely", ["a-cpe", "a-cpe2"])
    assert kinds(group["missing"]) == ["cable_or_device_not_distinguished"]


@pytest.mark.parametrize(
    "event",
    [
        dict(id="e1", device_id="sw", port="ether2", kind="link_down", at=T0),
        dict(id="e1", device_id="sw", port=None, kind="link_down", at=T0),
        dict(id="e1", device_id="sw", port="ether5", kind="log", at=T0),
        dict(id="e1", device_id="sw", port="ether5", kind="link_down", at=T0 - timedelta(hours=2)),
    ],
    ids=["another port", "no port", "log text only", "long before"],
)
def test_event_that_does_not_show_this_link_down_now_is_not_used(event):
    groups = run([alert("a-cpe", "cpe", 1)], [link("cpe", "sw", port="ether5")], events=[event])
    assert [(g["kind"], g["level"]) for g in groups] == [("none", "unknown")]


# A neighbor link: no direction, so never a way up. It may point at one link, and only as possible.


def port_down(device="sw", port="ether3", minutes=0.5, id="e1"):
    return dict(id=id, device_id=device, port=port, kind="link_down", at=at(minutes))


def beside(**given):
    """A router that failed, seen by a surviving switch on ether3. No dependency is set."""
    return (
        dict(
            alerts=[alert("a-x", "x", 1)],
            links=[link("sw", "x", "neighbor", a_port="ether3")],
            health=seen("x", "sw"),
            events=[port_down()],
        )
        | given
    )


def test_neighbor_whose_surviving_end_saw_the_port_go_down_points_at_that_link_as_possible():
    groups = run(**beside())
    assert groups == [
        dict(
            root=dict(device="sw", port="ether3"),
            kind="link",
            level="possible",
            members=["a-x"],
            evidence_for=[dict(kind="link_down", id="e1", at=at(0.5))],
            evidence_against=[],
            missing=[dict(kind="direction_not_recorded", id="sw>x:neighbor", at=None)],
            rule_version=6,
            planned=None,
            paths=[
                dict(
                    device="x",
                    links=[dict(id="sw>x:neighbor", method="neighbor", confidence="confirmed")],
                    more=0,
                )
            ],
        )
    ]


def test_neighbor_recorded_from_the_failed_end_uses_the_far_port():
    given = beside(links=[link("x", "sw", "neighbor", port="ether3", a_port="ether1")])
    group = only(run(**given), "link")
    assert (group["root"], group["level"]) == (dict(device="sw", port="ether3"), "possible")
    given = beside(links=[link("x", "sw", "neighbor", a_port="ether1")])
    assert [(g["kind"], g["level"]) for g in run(**given)] == [("none", "unknown")]


@pytest.mark.parametrize(
    "event",
    [
        port_down(port="ether4"),
        port_down(device="x", port="ether3"),
        port_down(minutes=-120),
        port_down() | dict(kind="log"),
    ],
    ids=["another port", "the failed end", "long before", "log text only"],
)
def test_neighbor_without_a_port_down_at_the_surviving_end_proves_nothing(event):
    groups = run(**beside(events=[event]))
    assert [(g["kind"], g["level"], g["root"]) for g in groups] == [("none", "unknown", None)]
    assert "link_without_direction" in kinds(groups[0]["missing"])


def test_neighbor_with_no_event_proves_nothing():
    groups = run(**beside(events=[]))
    assert [(g["kind"], g["level"], g["root"]) for g in groups] == [("none", "unknown", None)]


def test_neighbor_end_that_also_failed_is_not_a_surviving_end():
    given = beside()
    given["alerts"].append(alert("a-sw", "sw", 1))
    assert [(g["kind"], g["level"]) for g in run(**given)] == [("none", "unknown")] * 2


@pytest.mark.parametrize("confidence", ["not_recorded", "expired", None])
def test_neighbor_link_that_is_not_known_for_that_time_is_not_used(confidence):
    given = beside()
    given["links"][0]["confidence"] = confidence
    assert [(g["kind"], g["level"]) for g in run(**given)] == [("none", "unknown")]


def test_neighbor_link_last_known_is_named_as_stale():
    given = beside()
    given["links"][0]["confidence"] = "last_known"
    group = only(run(**given), "link")
    assert kinds(group["missing"]) == ["direction_not_recorded", "stale_link"]


def test_neighbor_two_devices_seen_on_one_surviving_port_are_one_group():
    given = beside()
    given["alerts"].append(alert("a-y", "y", 1.5))
    given["links"].append(link("sw", "y", "neighbor", a_port="ether3"))
    groups = run(**given)
    assert len(groups) == 1
    assert groups[0]["members"] == ["a-x", "a-y"]
    assert (groups[0]["kind"], groups[0]["level"]) == ("link", "possible")
    assert kinds(groups[0]["missing"]) == ["direction_not_recorded"] * 2 + ["no_history"]


def test_neighbor_never_changes_a_group_that_stands_without_it():
    given = beside()
    given["alerts"].append(alert("a-leaf", "leaf", 2))
    given["links"].append(link("leaf", "x"))
    given["health"] += seen("leaf")
    groups = run(**given)
    assert [(g["kind"], g["root"], g["level"]) for g in groups] == [("device", "x", "likely")]
    assert groups == run(**given | dict(events=[]))


def test_neighbor_never_names_a_device_and_never_reaches_likely():
    for links in (
        [link("sw", "x", "neighbor", a_port="ether3")],
        [link("x", "sw", "neighbor", port="ether3")],
        [link("sw", "x", "neighbor", a_port="ether3"), link("x", "sw", "neighbor", port="ether3")],
    ):
        groups = run(**beside(links=links))
        assert [(g["kind"], g["level"], g["root"]["device"]) for g in groups] == [
            ("link", "possible", "sw")
        ]


def test_device_with_a_declared_way_up_is_not_regrouped_by_a_neighbor():
    given = outage()
    given["links"] += [link("sw", "c1", "neighbor", a_port="ether3")]
    given["events"] = [port_down()]
    group = only(run(**given), "device")
    assert (group["root"], group["level"], len(group["members"])) == ("root", "likely", 3)


def test_healthy_device_on_the_same_surviving_port_is_a_conflict():
    given = beside()
    given["links"].append(link("same", "sw", port="ether3"))
    given["health"].append(sample("same", 4))
    group = only(run(**given), "link")
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="same", at=at(4))]


def test_neighbor_that_names_the_same_pair_shows_a_declared_link_is_current():
    given = outage()
    given["links"] += [
        link("root", "c1", "neighbor", seen=-2),
        link("c2", "root", "neighbor", "last_known", seen=-90),
        link("c2", "elsewhere", "neighbor", seen=-2),
    ]
    group = only(run(**given), "device")
    assert group["evidence_for"] == [
        dict(kind="link_seen", id="root>c1:neighbor", at=at(-2)),
        dict(kind="offline", id="a-root", at=at(0)),
    ]
    assert group["level"] == "likely"


def test_neighbor_says_nothing_about_a_link_that_discovery_already_confirms():
    given = outage(method="unifi")
    given["links"].append(link("root", "c1", "neighbor", seen=-2))
    assert kinds(only(run(**given), "device")["evidence_for"]) == ["offline"]


def test_neighbor_seen_long_ago_is_not_when_the_failure_began():
    given = family(2, 2)
    given["links"] += [
        link("c0", "sw", "neighbor", seen=-600),
        link("sw", "c1", "neighbor", seen=3),
    ]
    group = only(run(**given), "device")
    assert (group["root"], group["level"]) == ("sw", "possible")
    assert kinds(group["evidence_for"]) == ["link_seen", "link_seen"]
    assert group["evidence_against"] == []


# Rule 6: likely needs all four


def test_rule6_likely_when_all_four_hold():
    group = only(run(**outage()), "device")
    assert group["level"] == "likely"
    assert group["evidence_for"] == [dict(kind="offline", id="a-root", at=at(0))]
    assert group["evidence_against"] == []
    assert group["missing"] == []


def test_rule6_no_direct_evidence_is_possible():
    assert only(run(**family(2, 2)), "device")["level"] == "possible"


def test_rule6_root_that_began_after_the_symptoms_plus_the_delay_is_possible():
    given = outage(child_minutes=-2)
    group = only(run(**given), "device")
    assert group["level"] == "possible"
    assert kinds(group["evidence_against"]) == ["symptom_first", "symptom_first"]


def test_rule6_root_within_the_detection_delay_of_the_first_symptom_is_likely():
    assert only(run(**outage(child_minutes=-0.9)), "device")["level"] == "likely"


def test_rule6_unknown_interval_gives_no_detection_delay():
    given = outage(child_minutes=-0.9)
    given["health"] = []
    assert only(run(**given), "device")["level"] == "possible"


def test_rule6_last_known_link_is_possible_and_named_as_stale():
    group = only(run(**outage(method="wireless", confidence="last_known")), "device")
    assert group["level"] == "possible"
    assert group["missing"] == [
        dict(kind="stale_link", id="c1>root:wireless", at=None),
        dict(kind="stale_link", id="c2>root:wireless", at=None),
    ]


@pytest.mark.parametrize("method", ["unifi", "wireless", "proxmox"])
def test_rule6_confirmed_discovered_link_allows_likely(method):
    assert only(run(**outage(method=method)), "device")["level"] == "likely"


@pytest.mark.parametrize("confidence", ["not_recorded", "expired", "guessed", None])
def test_rule3_only_declared_confirmed_and_last_known_links_are_followed(confidence):
    given = outage()
    for row in given["links"]:
        row["confidence"] = confidence
    assert {g["kind"] for g in run(**given)} == {"none"}


def test_rule3_neighbor_link_has_no_direction_and_is_never_a_way_up():
    given = outage(method="neighbor")
    given["links"] += [link("root", "c1", "neighbor"), link("root", "c2", "neighbor")]
    groups = run(**given)
    assert [(g["kind"], g["level"]) for g in groups] == [("none", "unknown")] * 3
    for group in groups:
        assert "link_without_direction" in kinds(group["missing"])
        assert "no_upstream_link" in kinds(group["missing"])


def test_rule3_far_end_that_is_not_a_managed_device_is_not_a_parent():
    given = outage()
    for row in given["links"]:
        row["b_device"], row["b_identity"] = None, "switch"
    groups = run(**given)
    assert [(g["kind"], g["level"]) for g in groups] == [("none", "unknown")] * 3
    assert all("no_upstream_link" in kinds(g["missing"]) for g in groups)


def test_rule6_evidence_against_is_possible():
    given = outage()
    given["health"].append(sample("root", 3))
    assert only(run(**given), "device")["level"] == "possible"


def test_rule6_link_declared_by_a_person_allows_likely():
    group = only(run(**outage(method="vpn_target", confidence="declared")), "device")
    assert (group["level"], group["missing"]) == ("likely", [])


# Rule 7: evidence against


def test_rule7_upstream_that_still_answers_is_a_conflict_never_likely():
    given = outage()
    given["health"].append(sample("root", 3))
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="health_up", id="root", at=at(3))]
    assert group["level"] == "possible"


def test_rule7_sample_from_before_the_failure_or_after_now_is_not_fresh():
    given = outage()
    given["health"] += [sample("root", -0.5), sample("root", 11), sample("root", 3, up=False)]
    assert only(run(**given), "device")["level"] == "likely"


def verdict(id, device, passing=(), failing=(), minutes=3):
    places = {str(p): dict(state="ok", at=at(minutes)) for p in passing}
    places |= {str(p): dict(state="fail", at=at(minutes)) for p in failing}
    return dict(
        id=id,
        device_id=device,
        state="failing" if failing else "passing",
        since=at(0) if failing else None,
        failing=list(failing),
        passing=list(passing),
        silent=[],
        by_vantage=places,
    )


def test_rule7_passing_check_from_the_root_is_a_conflict():
    given = outage()
    given["checks"] = [verdict("k1", "root", passing=["server"])]
    group = only(run(**given), "device")
    assert group["evidence_against"] == [
        dict(kind="check_passing", id="k1", at=at(3), place="server")
    ]
    assert group["evidence_for"] == [dict(kind="offline", id="a-root", at=at(0))]
    assert group["level"] == "possible"


def test_rule7_check_that_passed_before_the_failure_or_on_another_device_is_not_a_conflict():
    given = outage()
    given["checks"] = [
        verdict("k1", "root", passing=["server"], minutes=-1),
        verdict("k2", "c1", passing=["server"]),
    ]
    assert only(run(**given), "device")["level"] == "likely"


def test_rule7_check_failing_from_one_place_and_passing_from_another_shows_both():
    given = outage()
    given["checks"] = [verdict("k1", "root", passing=["agent-9"], failing=["server"])]
    group = only(run(**given), "device")
    assert dict(kind="check_failing", id="k1", at=at(0)) in group["evidence_for"]
    assert kinds(group["evidence_against"]) == ["check_passing"]
    assert group["level"] == "possible"


def test_rule7_symptom_older_than_the_root_failure_beyond_the_delay():
    given = outage()
    given["alerts"][1] = alert("a-c1", "c1", -3)
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="symptom_first", id="a-c1", at=at(-3))]
    assert group["level"] == "possible"


def test_healthy_sibling_on_the_same_path_is_a_conflict():
    given = outage()
    given["links"].append(link("c3", "root"))
    given["health"].append(sample("c3", 4))
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="c3", at=at(4))]
    assert group["level"] == "possible"


def test_healthy_device_two_hops_below_the_root_is_a_conflict():
    given = outage()
    given["links"] += [link("quiet", "root"), link("leaf", "quiet")]
    given["health"].append(sample("leaf", 4))
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="leaf", at=at(4))]


def test_failing_device_is_never_called_healthy_but_a_device_behind_it_can_be():
    given = outage()
    given["alerts"][2] = alert("a-c2", "c2", 9)
    given["health"].append(sample("c2", 9.5))
    assert only(run(**given), "device")["level"] == "likely"
    given["links"].append(link("leaf", "c2"))
    given["health"].append(sample("leaf", 4))
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="leaf", at=at(4))]


def test_sibling_with_no_fresh_sample_is_not_called_healthy():
    given = outage()
    given["links"].append(link("c3", "root"))
    given["health"].append(sample("c3", -1))
    assert only(run(**given), "device")["level"] == "likely"


def test_healthy_device_on_another_port_does_not_conflict_with_a_link():
    given = cable(checks=[verdict("k1", "cpe", passing=["agent-9"], minutes=2)])
    given["health"] += [*seen("other"), sample("other", 4), sample("sw", 4)]
    assert only(run(**given), "link")["level"] == "likely"
    given["links"].append(link("same", "sw", port="ether5"))
    given["health"].append(sample("same", 4))
    group = only(run(**given), "link")
    assert group["evidence_against"] == [dict(kind="dependent_healthy", id="same", at=at(4))]
    assert group["level"] == "possible"


def test_rule7_sample_from_the_root_at_the_moment_its_failure_began_is_fresh():
    given = outage()
    given["health"].append(sample("root", 0))
    group = only(run(**given), "device")
    assert group["evidence_against"] == [dict(kind="health_up", id="root", at=at(0))]
    assert group["level"] == "possible"


# The path walked from each member up to the root, and the standing of each link on it


def hop(child, parent, method="operator", confidence="declared"):
    return dict(id=f"{child}>{parent}:{method}", method=method, confidence=confidence)


def test_paths_name_each_member_device_and_the_links_walked_up_to_the_root():
    group = only(run(**outage()), "device")
    assert group["paths"] == [
        dict(device="root", links=[], more=0),
        dict(device="c1", links=[hop("c1", "root")], more=0),
        dict(device="c2", links=[hop("c2", "root")], more=0),
    ]


def test_path_lists_links_in_order_from_the_member_with_each_links_method_and_confidence():
    alerts = [alert("a-core", "core", 0), alert("a-dist", "dist", 1), alert("a-edge", "edge", 2)]
    links = [
        link("edge", "dist", "unifi", "last_known"),
        link("dist", "core", "proxmox"),
        link("edge", "core", "wireless", "expired"),
    ]
    (group,) = run(alerts, links, seen("core", "dist", "edge"))
    assert group["paths"] == [
        dict(device="core", links=[], more=0),
        dict(device="dist", links=[hop("dist", "core", "proxmox", "confirmed")], more=0),
        dict(
            device="edge",
            links=[
                hop("edge", "dist", "unifi", "last_known"),
                hop("dist", "core", "proxmox", "confirmed"),
            ],
            more=0,
        ),
    ]


def test_path_to_a_parent_named_without_a_failure_of_its_own_ends_on_the_link_to_it():
    given = family(2, 4)
    given["alerts"].append(alert("a-leaf", "leaf", 2))
    given["links"].append(link("leaf", "c1"))
    group = only(run(**given), "device")
    assert group["root"] == "sw"
    assert group["paths"] == [
        dict(device="c0", links=[hop("c0", "sw")], more=0),
        dict(device="c1", links=[hop("c1", "sw")], more=0),
        dict(device="leaf", links=[hop("leaf", "c1"), hop("c1", "sw")], more=0),
    ]


def test_path_to_a_link_root_ends_on_that_link():
    group = only(run(**family(2, 4, port="ether5")), "link")
    assert group["paths"] == [
        dict(device="c0", links=[hop("c0", "sw")], more=0),
        dict(device="c1", links=[hop("c1", "sw")], more=0),
    ]
    given = cable(checks=[verdict("k1", "cpe", passing=["agent-9"], minutes=2)])
    assert only(run(**given), "link")["paths"] == [
        dict(device="cpe", links=[hop("cpe", "sw")], more=0)
    ]


def test_child_named_by_a_port_down_is_its_own_root_and_those_behind_it_walk_to_it():
    given = cable()
    given["alerts"].append(alert("a-leaf", "leaf", 2))
    given["links"].append(link("leaf", "cpe"))
    given["health"] += seen("leaf")
    (group,) = run(**given)
    assert group["paths"] == [
        dict(device="cpe", links=[], more=0),
        dict(device="leaf", links=[hop("leaf", "cpe")], more=0),
    ]


def test_groups_with_no_path_walked_have_no_paths():
    devices, alerts = forty()
    assert only(run(alerts, vantages=[agent(devices)]), "vantage")["paths"] == []
    assert [g["paths"] for g in run([alert("a", "r1"), alert("b", "r1", 1, "cpu")])] == [[], []]


def test_paths_are_capped_at_twenty_devices_first_to_fail_first_and_the_rest_are_counted():
    given = outage()
    for n in range(30):
        given["alerts"].append(alert(f"a-x{n:02}", f"x{n:02}", 3 - n / 100))
        given["links"].append(link(f"x{n:02}", "root"))
    group = only(run(**given), "device")
    assert len(group["members"]) == 33
    assert len(group["paths"]) == MAX_EVIDENCE + 1
    assert [row["device"] for row in group["paths"][:4]] == ["root", "c1", "c2", "x29"]
    assert group["paths"][-1] == dict(kind="more", id=None, at=None, count=13)


def test_long_path_keeps_the_twenty_links_nearest_the_member_and_counts_the_rest():
    names = [f"n{n:02}" for n in range(26)]
    early = dict(n25=0.9, n20=0.95)
    alerts = [alert(f"a-{d}", d, early.get(d, 1)) for d in names]
    links = [link(child, parent) for parent, child in zip(names, names[1:], strict=False)]
    (group,) = run(alerts, links, seen(*names))
    deepest = next(row for row in group["paths"] if row["device"] == "n25")
    assert [h["id"] for h in deepest["links"][:2]] == ["n25>n24:operator", "n24>n23:operator"]
    assert (len(deepest["links"]), deepest["more"]) == (MAX_EVIDENCE, 5)
    assert next(row for row in group["paths"] if row["device"] == "n20")["more"] == 0


def test_path_through_a_loop_ends():
    alerts = [alert(f"a-{d}", d, 1) for d in ("p", "q", "r")]
    links = [link("p", "q"), link("q", "r"), link("r", "p")]
    (group,) = run(alerts, links, seen("p", "q", "r"))
    assert sorted(len(row["links"]) for row in group["paths"]) == [0, 1, 2]


def test_paths_are_the_same_whatever_order_the_rows_arrive_in():
    given = family(3, 4, port="ether5")
    given["alerts"] += [alert("a-leaf", "leaf", 2), alert("a-leaf2", "leaf2", 2)]
    given["links"] += [link("leaf", "c1"), link("leaf2", "c1", "unifi")]
    expected = run(**given)[0]["paths"]
    for key in ("alerts", "links", "health"):
        given[key] = given[key][::-1]
    assert run(**given)[0]["paths"] == expected


# Maintenance: a held alert is still a failure, and a group it explains is planned, never likely


def planned_outage(root=60, c1=None, c2=None):
    given = outage()
    given["alerts"] = [
        alert("a-root", "root", 0, held=root),
        alert("a-c1", "c1", 1, held=c1),
        alert("a-c2", "c2", 1, held=c2),
    ]
    return given


def test_maintenance_on_the_root_makes_the_group_planned_and_keeps_its_dependents_listed():
    (group,) = run(**planned_outage())
    assert (group["kind"], group["root"], group["level"]) == ("device", "root", "planned")
    assert group["members"] == ["a-root", "a-c1", "a-c2"]
    assert group["planned"] == dict(
        root_held=True, until=at(60), held=["a-root"], not_held=["a-c1", "a-c2"]
    )
    assert group["evidence_for"] == [dict(kind="offline", id="a-root", at=at(0))]


def test_maintenance_on_every_member_is_planned_and_no_alert_is_dropped():
    (group,) = run(**planned_outage(root=60, c1=45, c2=90))
    assert (group["kind"], group["root"], group["level"]) == ("device", "root", "planned")
    assert group["planned"] == dict(
        root_held=True, until=at(60), held=["a-root", "a-c1", "a-c2"], not_held=[]
    )


def test_maintenance_on_a_dependent_only_leaves_the_group_ordinary():
    (group,) = run(**planned_outage(root=None, c1=60))
    assert (group["root"], group["level"], group["planned"]) == ("root", "likely", None)


def test_held_failure_counts_when_walking_upstream():
    alerts = [
        alert("a-core", "core", 0),
        alert("a-dist", "dist", 1, held=60),
        alert("a-edge", "edge", 2),
    ]
    links = [link("edge", "dist"), link("dist", "core")]
    (group,) = run(alerts, links, seen("core", "dist", "edge"))
    assert (group["root"], group["level"], len(group["members"])) == ("core", "likely", 3)


def test_maintenance_that_has_ended_with_the_root_still_down_is_an_ordinary_group():
    for ended in (10, 9, -5):
        (group,) = run(**planned_outage(root=ended))
        assert (group["level"], group["planned"]) == ("likely", None)
    (group,) = run(**planned_outage(root=10.1))
    assert group["level"] == "planned"


def test_root_with_one_alert_held_and_one_not_is_not_planned():
    given = planned_outage()
    given["alerts"].append(alert("a-k", "root", 0.5, "check:k1"))
    (group,) = run(**given)
    assert (group["level"], group["planned"]) == ("likely", None)


def test_lone_device_under_maintenance_is_planned_with_no_root():
    (group,) = run([alert("a", "r1", 0, held=30)])
    assert (group["kind"], group["root"], group["level"]) == ("none", None, "planned")
    assert group["planned"] == dict(root_held=False, until=at(30), held=["a"], not_held=[])


def test_children_all_under_maintenance_with_a_silent_parent_are_planned():
    given = family(2, 2)
    for row in given["alerts"]:
        row["held_until"] = at(40 if row["id"] == "a-c0" else 20)
    (group,) = run(**given)
    assert (group["kind"], group["root"], group["level"]) == ("device", "sw", "planned")
    assert group["planned"] == dict(
        root_held=False, until=at(20), held=["a-c0", "a-c1"], not_held=[]
    )
    given["alerts"][0]["held_until"] = None
    (group,) = run(**given)
    assert (group["level"], group["planned"]) == ("possible", None)


def test_lost_vantage_whose_devices_are_all_under_maintenance_is_planned():
    alerts = [alert("a1", "r1", 1, held=30), alert("a2", "r2", 1, held=30)]
    (group,) = run(alerts, vantages=[agent(["r1", "r2"])])
    assert (group["kind"], group["root"], group["level"]) == ("vantage", "agent-1", "planned")


def test_planned_group_never_carries_another_level_and_sorts_last():
    given = planned_outage()
    given["alerts"] += [alert("a-lone", "lone", 0), alert("a-m", "m", 0, held=30)]
    groups = run(**given)
    assert [(g["level"], g["members"]) for g in groups] == [
        ("unknown", ["a-lone"]),
        ("planned", ["a-root", "a-c1", "a-c2"]),
        ("planned", ["a-m"]),
    ]
    for group in groups:
        assert (group["planned"] is not None) == (group["level"] == "planned")
        assert "likely" not in repr(group) and "possible" not in repr(group)


def test_vantage_is_never_the_held_root_even_when_it_shares_an_id_with_a_device():
    alerts = [alert("a1", "r1", 1, held=30), alert("a2", "r2", 1)]
    group = only(run(alerts, vantages=[agent(["r1", "r2"], id="r1")]), "vantage")
    assert (group["level"], group["planned"]) == ("likely", None)


def test_port_down_on_a_child_under_maintenance_is_planned():
    given = cable()
    given["alerts"] = [alert("a-cpe", "cpe", 1, held=30)]
    (group,) = run(**given)
    assert (group["kind"], group["root"], group["level"]) == ("device", "cpe", "planned")
    assert group["planned"] == dict(root_held=True, until=at(30), held=["a-cpe"], not_held=[])


@pytest.mark.parametrize("value", [True, False, None])
def test_alert_that_carries_a_held_flag_is_refused_and_told_the_right_field(value):
    given = outage()
    given["alerts"][2]["held"] = value
    with pytest.raises(ValueError, match="held_until"):
        run(**given)


def test_alert_whose_held_mark_is_null_is_not_held():
    given = outage()
    assert all(row["held_until"] is None for row in given["alerts"])
    assert only(run(**given), "device")["level"] == "likely"


def test_alert_with_no_held_mark_at_all_is_not_held():
    given = outage()
    for row in given["alerts"]:
        del row["held_until"]
    assert only(run(**given), "device")["level"] == "likely"


def test_alerts_with_no_shared_path_are_one_group_each():
    alerts = [alert("a1", "r1", 0), alert("a2", "r1", 1, "check:k1"), alert("a3", "r1", 2, "cpu")]
    groups = run(alerts)
    assert [(g["kind"], g["level"], g["members"]) for g in groups] == [
        ("none", "unknown", ["a1"]),
        ("none", "unknown", ["a2"]),
        ("none", "unknown", ["a3"]),
    ]
    assert [kinds(g["missing"]) for g in groups] == [["no_history", "no_upstream_link"]] * 2 + [[]]


# Rule 8: what is missing


def test_rule8_device_without_history_is_named():
    given = outage()
    given["health"] = seen("root", "c1")
    group = only(run(**given), "device")
    assert group["missing"] == [dict(kind="no_history", id="c2", at=None)]


def test_rule8_gap_of_one_of_several_vantages_is_named():
    given = outage()
    gap = dict(start=at(-1), stop=None)
    given["vantages"] = [
        agent(["root"], heartbeat=9.9, gaps=[gap]),
        agent(["root"], heartbeat=9.9, id="poller"),
    ]
    group = only(run(**given), "device")
    assert group["missing"] == [dict(kind="vantage_gap", id="agent-1", at=at(-1))]
    assert group["level"] == "likely"


def test_rule8_lone_failure_says_what_it_lacks():
    groups = run([alert("a", "r1", 0)])
    assert groups == [
        dict(
            root=None,
            kind="none",
            level="unknown",
            members=["a"],
            evidence_for=[],
            evidence_against=[],
            missing=[
                dict(kind="no_history", id="r1", at=None),
                dict(kind="no_upstream_link", id="r1", at=None),
            ],
            rule_version=6,
            planned=None,
            paths=[],
        )
    ]


def test_rule8_more_dependents_than_the_bound_is_said_and_is_never_likely():
    given = outage()
    given["links"] += [link(f"q{n:04}", "root") for n in range(MAX_DEPENDENTS + 1)]
    group = only(run(**given), "device")
    assert group["level"] == "possible"
    assert dict(kind="dependents_unchecked", id="root", at=None) in group["missing"]
    given["links"].pop()
    assert only(run(**given), "device")["level"] == "likely"


# Order, separation and determinism


def test_order_is_level_then_size_then_first_alert_then_root():
    alerts = (
        [alert(f"a-big{n}", f"big{n}", 2) for n in range(3)]
        + [alert("a-big", "big", 2)]
        + [alert("a-m", "m", 1), alert("a-m1", "m1", 1), alert("a-m2", "m2", 1)]
        + [alert("a-l", "l", 1), alert("a-l1", "l1", 1), alert("a-l2", "l2", 1)]
        + [alert("a-e", "e", 1.5), alert("a-e1", "e1", 1.5), alert("a-e2", "e2", 1.5)]
        + [alert("a-p0", "p0", 0), alert("a-p1", "p1", 0)]
        + [alert("a-z", "z", 0), alert("a-y", "y", 0)]
    )
    links = (
        [link(f"big{n}", "big") for n in range(3)]
        + [link("m1", "m"), link("m2", "m"), link("l1", "l"), link("l2", "l")]
        + [link("e1", "e"), link("e2", "e")]
        + [link("p0", "sw"), link("p1", "sw")]
    )
    devices = {a["device_id"] for a in alerts}
    groups = run(alerts, links, seen(*devices))
    assert [(g["level"], g["root"], len(g["members"])) for g in groups] == [
        ("likely", "big", 4),
        ("likely", "l", 3),
        ("likely", "m", 3),
        ("likely", "e", 3),
        ("possible", "sw", 2),
        ("unknown", None, 1),
        ("unknown", None, 1),
    ]
    assert [g["members"] for g in groups[5:]] == [["a-y"], ["a-z"]]


def test_unrelated_faults_at_once_are_two_incidents():
    one, two = outage(), outage()
    for key in ("alerts", "links", "health"):
        for row in two[key]:
            for field in ("id", "device_id", "a_device", "b_device"):
                if field in row:
                    row[field] = "second-" + row[field]
    groups = run(one["alerts"] + two["alerts"], one["links"] + two["links"], one["health"])
    assert [g["root"] for g in groups] == ["root", "second-root"]
    assert [g["members"] for g in groups] == [
        ["a-root", "a-c1", "a-c2"],
        ["second-a-root", "second-a-c1", "second-a-c2"],
    ]


def test_two_sites_with_overlapping_addresses_stay_apart():
    def site(name, child_minutes):
        given = outage(child_minutes)
        addresses = dict(root="192.0.2.1", c1="192.0.2.10", c2="192.0.2.11")
        for key in ("alerts", "links", "health"):
            for row in given[key]:
                for field in ("id", "device_id", "a_device", "b_device"):
                    if field in row:
                        row[field] = f"{name}-{row[field]}"
                device = row.get("device_id") or row["a_device"]
                row["address"] = addresses[device.removeprefix(name + "-")]
                row["hostname"] = "gateway"
        return given

    north, south = site("north", 1), site("south", 2)
    groups = run(
        north["alerts"] + south["alerts"],
        north["links"] + south["links"],
        north["health"] + south["health"],
    )
    assert [g["root"] for g in groups] == ["north-root", "south-root"]
    assert all(m.startswith("north-") for m in groups[0]["members"])
    assert all(m.startswith("south-") for m in groups[1]["members"])
    for given in (north, south):
        for key in ("alerts", "links", "health"):
            for row in given[key]:
                del row["address"], row["hostname"]
    assert groups == run(
        north["alerts"] + south["alerts"],
        north["links"] + south["links"],
        north["health"] + south["health"],
    )


def test_devices_with_no_recorded_link_are_never_grouped_by_guess():
    alerts = [alert(f"a{n}", f"r{n}", 0) for n in range(5)]
    for row, n in zip(alerts, range(5), strict=True):
        row["address"], row["hostname"] = f"198.51.100.{n}", f"site-a-r{n}"
    groups = run(alerts)
    assert [(g["kind"], g["level"], len(g["members"])) for g in groups] == [
        ("none", "unknown", 1)
    ] * 5


def test_alert_that_is_not_a_failure_is_never_evidence_or_a_symptom():
    given = outage()
    given["alerts"] += [
        alert("a-cpu", "root", 0, "cpu_load"),
        alert("a-flap", "c9", 1, "link_flapping"),
    ]
    given["alerts"][0] = alert("a-root", "root", 0, "link_errors_rising")
    groups = run(**given)
    group = only(groups, "device")
    assert (group["root"], group["level"], group["evidence_for"]) == ("root", "possible", [])
    assert group["members"] == ["a-c1", "a-c2"]
    assert sorted(g["members"] for g in groups if g["kind"] == "none") == [
        ["a-cpu"],
        ["a-flap"],
        ["a-root"],
    ]


def test_other_alerts_of_a_grouped_device_stay_listed_separately():
    given = outage()
    given["alerts"].append(alert("a-cpu", "c1", -600, "cpu_load"))
    groups = run(**given)
    assert only(groups, "device")["members"] == ["a-root", "a-c1", "a-c2"]
    assert only(groups, "none")["members"] == ["a-cpu"]


def everything():
    """One input that produces every kind of group and most kinds of evidence."""
    given = outage()
    alerts = given["alerts"] + [
        alert("a-s0", "s0", 1),
        alert("a-s1", "s1", 1.5, "check:k3"),
        alert("a-v0", "v0", 1),
        alert("a-v1", "v1", 2),
        alert("a-cpe", "cpe", 1),
        alert("a-lone", "lone", 3),
        alert("a-cpu", "c1", 4, "cpu_load"),
        alert("a-x", "x", 0),
        alert("a-y", "y", 0),
        alert("a-nb", "nb", 1),
    ]
    links = given["links"] + [
        link("c3", "root"),
        link("s0", "sw", "wireless", "last_known"),
        link("s1", "sw", "unifi"),
        link("s2", "sw", "unifi"),
        link("cpe", "hub", port="ether5"),
        link("cpe", "sw", "unifi"),
        link("lone", "c1", "neighbor"),
        link("hub", "nb", "neighbor", a_port="ether9"),
        link("root", "c1", "neighbor", seen=-2),
        link("x", "y"),
        link("y", "x"),
        link("lone", "gone", "unifi", "not_recorded"),
    ]
    health = given["health"] + [
        sample("root", 3),
        sample("c3", 4),
        sample("s2", 5),
        sample("sw", 6),
        *seen("s0", "s1", "hub", "x"),
    ]
    checks = [
        verdict("k1", "root", passing=["agent-9"], failing=["server"]),
        verdict("k2", "sw", passing=["server"]),
    ]
    events = [
        dict(id="e2", device_id="hub", port="ether5", kind="link_down", at=at(0.7)),
        dict(id="e1", device_id="hub", port="ether5", kind="link_down", at=at(0.5)),
        dict(id="e3", device_id="hub", port="ether5", kind="log", at=at(0.5)),
        dict(id="e4", device_id="hub", port="ether9", kind="link_down", at=at(0.9)),
    ]
    vantages = [
        agent(["v0", "v1"], gaps=[dict(start=at(0), stop=at(1)), dict(start=at(-9), stop=at(-8))]),
        agent(["root", "c1"], heartbeat=9.9, gaps=[dict(start=at(0), stop=None)], id="agent-2"),
        agent(["root", "c1"], heartbeat=9.9, id="poller"),
    ]
    return [alerts, links, health, checks, events, vantages]


def test_everything_case_covers_every_kind_and_level():
    groups = correlate(NOW, *everything())
    assert {g["kind"] for g in groups} == {"device", "link", "vantage", "none"}
    assert {g["level"] for g in groups} == {"likely", "possible", "unknown"}


def test_shuffled_inputs_give_the_identical_answer():
    expected = correlate(NOW, *everything())
    shuffle = random.Random(10).shuffle
    for _ in range(50):
        given = copy.deepcopy(everything())
        for rows in given:
            shuffle(rows)
        for vantage in given[5]:
            shuffle(vantage["devices"])
            shuffle(vantage["gaps"])
        for check in given[3]:
            check["by_vantage"] = dict(sorted(check["by_vantage"].items(), reverse=True))
        assert correlate(NOW, *given) == expected


LOOP = """
from datetime import UTC, datetime
from app.services.correlation import correlate
at = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
names = [f"device-{n}" for n in range(12)]
alerts = [dict(id=f"a-{d}", device_id=d, metric="offline", fired_at=at) for d in names]
links = [
    dict(id=n, a_device=d, b_device=names[n - 1], method="operator", confidence="declared")
    for n, d in enumerate(names)
]
print([g["root"] for g in correlate(at, alerts, links, [], [], [], [])])
"""


def test_loop_gives_the_same_root_in_every_process():
    roots = {
        subprocess.run(
            [sys.executable, "-c", LOOP],
            env={"PYTHONHASHSEED": str(seed)},
            cwd=Path(__file__).parents[2],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for seed in range(1, 7)
    }
    assert roots == {"['device-1']\n"}


def test_same_input_twice_gives_the_same_answer():
    assert correlate(NOW, *everything()) == correlate(NOW, *everything())


# Bounds


def test_evidence_lists_are_capped_and_say_how_much_was_left_out():
    given = outage()
    quiet = [f"q{n:03}" for n in range(60)]
    given["links"] += [link(d, "root") for d in quiet]
    given["health"] += [sample(d, 4) for d in quiet]
    given["alerts"] += [alert(f"a-n{n:03}", f"n{n:03}", 1) for n in range(60)]
    given["links"] += [link(f"n{n:03}", "root") for n in range(60)]
    group = only(run(**given), "device")
    for name, total in (("evidence_against", 60), ("missing", 60)):
        rows = group[name]
        assert len(rows) == MAX_EVIDENCE + 1
        assert rows[-1] == dict(kind="more", id=None, at=None, count=total - MAX_EVIDENCE)
    assert len(group["members"]) == 63


def fleet(sites, per_site):
    alerts, links, health = [], [], []
    for s in range(sites):
        root = f"s{s:03}"
        alerts.append(alert(f"a-{root}", root, 0))
        health.append(sample(root, -1))
        for n in range(per_site):
            child = f"{root}-{n:03}"
            alerts.append(alert(f"a-{child}", child, 1))
            links.append(link(child, root, "unifi"))
            health.append(sample(child, -1))
    return alerts, links, health


def timed(*given):
    started = time.perf_counter()
    groups = run(*given)
    return groups, time.perf_counter() - started


def test_bounds_five_thousand_alerts_in_fifty_sites():
    groups, seconds = timed(*fleet(50, 99))
    print(f"correlate: 5,000 alerts, 4,950 links, 50 groups in {seconds:.3f} s")
    assert len(groups) == 50
    assert all(g["level"] == "likely" and len(g["members"]) == 100 for g in groups)
    assert seconds < 5


def test_bounds_five_thousand_devices_in_one_chain_or_one_loop():
    names = [f"d{n:04}" for n in range(5000)]
    alerts = [alert(f"a-{d}", d, 0) for d in names]
    chain = [link(child, parent) for parent, child in zip(names, names[1:], strict=False)]
    groups, seconds = timed(alerts, chain, seen(*names))
    print(f"correlate: chain of 5,000 failing devices in {seconds:.3f} s")
    assert [(g["root"], len(g["members"])) for g in groups] == [("d0000", 5000)]
    assert seconds < 5
    groups, seconds = timed(alerts, [*chain, link("d0000", "d4999")], seen(*names))
    print(f"correlate: loop of 5,000 failing devices in {seconds:.3f} s")
    assert [(g["level"], len(g["members"])) for g in groups] == [("possible", 5000)]
    assert seconds < 5


def test_bounds_five_thousand_unrelated_alerts():
    alerts = [alert(f"a{n:04}", f"r{n:04}", n / 1000) for n in range(5000)]
    links = [link(f"h{n:04}", f"r{n % 50:04}") for n in range(5000)]
    health = [sample(f"h{n:04}", 4) for n in range(5000)]
    groups, seconds = timed(alerts, links, health)
    print(f"correlate: 5,000 unrelated alerts, 5,000 links in {seconds:.3f} s")
    assert len(groups) == 5000
    assert {g["level"] for g in groups} == {"unknown"}
    assert seconds < 5


def test_bounds_two_thousand_devices_behind_one_port_with_a_thousand_link_downs():
    names = [f"d{n:04}" for n in range(2000)]
    alerts = [alert(f"a-{d}", d, 1) for d in names]
    links = [link(d, "sw", port="ether5") for d in names]
    events = [
        dict(id=f"e{n:04}", device_id="sw", port="ether5", kind="link_down", at=at(n / 1000))
        for n in range(1000)
    ]
    groups, seconds = timed(alerts, links, seen(*names), (), events)
    print(f"correlate: 2,000 devices behind one port, 1,000 link-down events in {seconds:.3f} s")
    assert [(g["kind"], g["level"], len(g["members"])) for g in groups] == [
        ("link", "likely", 2000)
    ]
    assert len(groups[0]["evidence_for"]) == MAX_EVIDENCE + 1
    assert seconds < 10
