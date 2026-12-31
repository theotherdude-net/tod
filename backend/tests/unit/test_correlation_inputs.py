"""Rows from the tables turned into what `correlate` reads. No database here."""

import ast
import inspect
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.services import correlation_inputs
from app.services.correlation import correlate
from app.services.correlation_inputs import MOST, POLLER, STATEMENTS, UNSCOPED, assemble

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
NOW = T0 + timedelta(minutes=10)
AGENT, OTHER_AGENT = UUID(int=71), UUID(int=72)
CHECK = UUID(int=90)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def alert(id, device, minutes=0, metric="offline", held=None):
    until = None if held is None else at(held)
    return dict(id=id, device_id=device, metric=metric, fired_at=at(minutes), held_until=until)


def device(
    id, upstream=None, status="online", seen=9, profile="inherit", seconds=None, polled=True
):
    return dict(
        id=id,
        polled=polled,
        upstream_id=upstream,
        status=status,
        last_seen=None if seen is None else at(seen),
        polling_profile=profile,
        polling_seconds=seconds,
    )


def check(agents=(), from_server=True, device_id="r1", id=CHECK):
    return dict(
        id=id,
        device_id=device_id,
        from_server=from_server,
        agents=list(agents),
        interval_s=60,
        failing_after=2,
        min_vantages=1,
    )


def reading(device, minutes, state="OK", by=AGENT):
    """What an agent's SNMP reading of one device leaves behind."""
    return dict(agent_id=by, subject=f"snmp:{device}", at=at(minutes), state=state)


def result(state, minutes, place=None, id=CHECK):
    return dict(check_id=id, vantage_id=place, at=at(minutes), state=state)


def agent(id=AGENT, seen=9, interval=60, targets=("r1",)):
    return dict(
        id=id,
        last_seen=None if seen is None else at(seen),
        interval_seconds=interval,
        targets={t: "192.0.2.1" for t in targets},
    )


def build(**rows):
    given = dict(alerts=[], devices=[], checks=[], results=[], events=[], agents=[], outages=[])
    given["readings"] = []
    return assemble(NOW, **(given | dict(heartbeat=at(9.9)) | rows))


def vantage(found, id):
    return next(v for v in found["vantages"] if v["id"] == id)


def test_no_rows_give_seven_empty_inputs_and_only_the_poller():
    found = build()
    assert set(found) == {"alerts", "links", "health", "checks", "events", "vantages", "cut"}
    assert [found[k] for k in ("alerts", "links", "health", "checks", "events", "cut")] == [[]] * 6
    assert found["vantages"] == [
        dict(id=POLLER, devices=[], heartbeat_at=at(9.9), gaps=[], max_silence_s=None, watches=[])
    ]


def test_what_it_returns_is_what_correlate_takes():
    found = build(
        alerts=[alert("a1", "r1"), alert("a2", "c1", 1), alert("a3", "c2", 1)],
        devices=[
            device("r1", status="offline", seen=0),
            device("c1", "r1", "offline", 1),
            device("c2", "r1", "offline", 1),
            device("r9"),
        ],
    )
    cut = found.pop("cut")
    groups = correlate(NOW, **found)
    assert cut == []
    assert [(g["kind"], g["root"], g["level"], g["members"]) for g in groups] == [
        ("device", "r1", "likely", ["a1", "a2", "a3"])
    ]
    assert groups[0]["missing"] == []


def test_the_poller_watches_every_device_it_has_polled_failing_or_not():
    found = build(
        alerts=[alert("a1", "r1")],
        devices=[device("r1", status="offline", seen=0), device("r9"), device("new", seen=None)],
    )
    poller = vantage(found, POLLER)
    assert (poller["devices"], poller["watches"]) == (["r1"], ["r1", "r9"])


def test_the_poller_does_not_watch_a_device_it_does_not_poll():
    found = build(devices=[device("r1"), device("remote", polled=False)])
    assert vantage(found, POLLER)["watches"] == ["r1"]
    assert {h["device_id"] for h in found["health"]} == {"r1", "remote"}


# What an agent's stored readings say


def test_agent_watches_the_devices_it_has_a_stored_reading_for():
    found = build(
        devices=[device("r5", polled=False), device("r6", polled=False), device("r7")],
        agents=[agent(interval=120)],
        readings=[reading("r6", 8, "UNKNOWN"), reading("r5", 9)],
    )
    one = vantage(found, str(AGENT))
    assert (one["watches"], one["samples_recorded"]) == (["r5", "r6"], True)
    assert dict(device_id="r5", at=at(9), up=True, interval_s=120) in found["health"]
    assert dict(device_id="r6", at=at(8), up=False, interval_s=120) in found["health"]


def test_agent_with_no_stored_reading_says_its_samples_are_not_recorded():
    one = vantage(build(agents=[agent()]), str(AGENT))
    assert one["samples_recorded"] is False
    assert "watches" not in one


@pytest.mark.parametrize(
    "row",
    [
        reading("gone", 9),
        reading("r5", 9, by=OTHER_AGENT),
        reading("r5", 9) | dict(subject="check:r5"),
        reading("r5", 9) | dict(subject="snmp:"),
    ],
)
def test_reading_of_an_unknown_device_or_agent_or_of_another_kind_is_not_used(row):
    found = build(devices=[device("r5", seen=None)], agents=[agent()], readings=[row])
    assert vantage(found, str(AGENT))["samples_recorded"] is False
    assert found["health"] == []


@pytest.mark.parametrize("state", ["UNKNOWN", "WARNING", None])
def test_only_a_reading_that_says_ok_is_a_good_sample(state):
    found = build(
        devices=[device("r5", seen=None)], agents=[agent()], readings=[reading("r5", 9, state)]
    )
    assert [h["up"] for h in found["health"]] == [False]


def behind_agent(readings):
    """Ten devices only an agent samples. A gateway and the two behind it fail for it."""
    names = [f"d{n}" for n in range(10)]
    upstream = dict(d1="d0", d2="d0")
    found = build(
        alerts=[
            alert(f"a{n}", d, n and 1, f"agent:{AGENT}:snmp:{d}") for n, d in enumerate(names[:3])
        ],
        devices=[
            device(
                d, upstream.get(d), "offline" if d in names[:3] else "online", None, polled=False
            )
            for d in names
        ],
        agents=[agent(targets=names)],
        readings=readings,
    )
    found.pop("cut")
    (group,) = correlate(NOW, **found)
    return group["root"], group["level"], [m["kind"] for m in group["missing"]]


def test_three_of_an_agents_ten_devices_failing_while_seven_answer_reads_likely():
    names = [f"d{n}" for n in range(10)]
    answers = [reading(d, 5) for d in names[3:]] + [reading(d, 5, "UNKNOWN") for d in names[:3]]
    assert behind_agent(answers) == ("d0", "likely", [])


def test_all_of_an_agents_devices_failing_to_answer_says_its_path_is_not_verified():
    names = [f"d{n}" for n in range(10)]
    assert behind_agent([reading(d, 5, "UNKNOWN") for d in names]) == (
        "d0",
        "possible",
        ["vantage_path_not_verified"],
    )


def test_agent_with_no_reading_stored_says_what_else_it_watches_is_not_recorded():
    assert behind_agent([]) == (
        "d0",
        "possible",
        ["no_history", "no_history", "no_history", "vantage_watch_not_recorded"],
    )


def test_reaching_the_limit_on_readings_is_reported_by_name():
    found = build(
        devices=[device("r5")],
        agents=[agent()],
        readings=[reading("r5", 9)],
        most=MOST | dict(readings=1),
    )
    assert found["cut"] == ["readings"]
    assert MOST["readings"] == 20_000


def test_the_readings_statement_takes_the_latest_snmp_reading_of_each_agent_and_device():
    sql = " ".join(str(STATEMENTS["readings"]).split())
    assert "DISTINCT ON (o.integration_id, o.subject)" in sql
    assert "o.provider = 'agent'" in sql and "o.subject LIKE :subject" in sql
    assert "o.observed_at >= :since AND o.observed_at <= :now" in sql
    assert "ORDER BY o.integration_id, o.subject, o.observed_at DESC" in sql
    assert "payload ->> 'state'" in sql and sql.count("payload") == 1


def test_the_devices_statement_says_whether_the_poller_polls_a_device_and_returns_no_secret():
    sql = " ".join(str(STATEMENTS["devices"]).split())
    asked = (
        "(d.encrypted_credentials IS NOT NULL OR d.encrypted_credentials_transit IS NOT NULL"
        " OR d.credential_profile_id IS NOT NULL) AS polled"
    )
    assert asked in sql
    assert "credential" not in sql.replace(asked, "")


def test_outage_with_nothing_the_poller_watches_answering_says_its_path_is_not_verified():
    found = build(
        alerts=[alert("a1", "r1"), alert("a2", "c1", 1)],
        devices=[device("r1", status="offline", seen=0), device("c1", "r1", "offline", 1)],
    )
    found.pop("cut")
    (group,) = correlate(NOW, **found)
    assert (group["root"], group["level"]) == ("r1", "possible")
    assert group["missing"] == [dict(kind="vantage_path_not_verified", id=POLLER, at=None)]


def test_alerts_pass_through_with_their_five_fields():
    row = alert("a1", "r1") | dict(message="gateway.example down", severity="critical")
    assert build(alerts=[row])["alerts"] == [alert("a1", "r1")]


# Links


def test_current_dependencies_become_declared_links_when_no_topology_is_given():
    found = build(devices=[device("r1"), device("c1", "r1"), device("c2", "r1")])
    assert found["links"] == [
        dict(
            id=f"dependency:{child}",
            a_device=child,
            b_device="r1",
            b_identity=None,
            a_port=None,
            b_port=None,
            method="operator",
            confidence="declared",
            last_confirmed=None,
        )
        for child in ("c1", "c2")
    ]


def test_topology_given_by_the_caller_is_used_as_it_is():
    links = [dict(id="l1", a_device="c1", b_device="r9", method="unifi", confidence="confirmed")]
    assert build(devices=[device("c1", "r1")], links=links)["links"] == links
    assert build(devices=[device("c1", "r1")], links=[])["links"] == []


# Health


def test_the_last_poll_is_one_sample_and_only_online_means_it_answered():
    found = build(
        devices=[
            device("up", status="online", seen=9),
            device("down", status="offline", seen=8),
            device("odd", status="unknown", seen=7),
            device("never", seen=None),
        ]
    )
    assert found["health"] == [
        dict(device_id="up", at=at(9), up=True, interval_s=None),
        dict(device_id="down", at=at(8), up=False, interval_s=None),
        dict(device_id="odd", at=at(7), up=False, interval_s=None),
    ]


@pytest.mark.parametrize(
    ("profile", "seconds", "interval"),
    [
        ("real-time", None, 10),
        ("balanced", None, 20),
        ("low-bandwidth", None, 300),
        ("custom", 45, 45),
        ("custom", None, None),
        ("inherit", None, None),
        ("inherit", 45, None),
        ("something-new", None, None),
    ],
)
def test_polling_interval_comes_from_the_profile_and_is_unknown_for_inherit(
    profile, seconds, interval
):
    found = build(devices=[device("r1", profile=profile, seconds=seconds)])
    assert found["health"][0]["interval_s"] == interval


# Checks


def test_each_check_is_judged_at_the_given_time_and_keeps_its_id_and_device():
    found = build(
        checks=[check(agents=[AGENT])],
        results=[
            result("fail", 9),
            result("fail", 8),
            result("ok", 9, AGENT),
            result("ok", 9, id=UUID(int=1)),
        ],
    )
    (judged,) = found["checks"]
    assert (judged["id"], judged["device_id"], judged["state"]) == (CHECK, "r1", "failing")
    assert (judged["failing"], judged["passing"], judged["since"]) == (["server"], [AGENT], at(8))
    assert judged["by_vantage"][AGENT]["at"] == at(9)


def test_check_with_no_results_is_unknown_not_passing():
    assert build(checks=[check()])["checks"][0]["state"] == "unknown"


# Events


def test_link_down_traps_and_log_lines_become_events_with_the_interface_as_port():
    found = build(
        events=[
            dict(id="e1", device_id="sw", at=at(1), source="trap", message="x", trap_interface="ether5"),
            dict(id="e2", device_id="sw", at=at(2), source="syslog", message="ether3 link down", trap_interface=None),
        ]
    )  # fmt: skip
    assert found["events"] == [
        dict(id="e1", device_id="sw", port="ether5", kind="link_down", at=at(1)),
        dict(id="e2", device_id="sw", port="ether3", kind="link_down", at=at(2)),
    ]


@pytest.mark.parametrize(
    "row",
    [
        dict(source="trap", message="linkDown", trap_interface=None),
        dict(source="trap", message="linkDown", trap_interface=""),
        dict(source="syslog", message=" link down", trap_interface=None),
        dict(source="syslog", message="ether3 link down", trap_interface=None, device_id=None),
    ],
    ids=["trap without a name", "trap with an empty name", "log without a name", "no device"],
)
def test_event_that_names_no_interface_or_no_device_is_left_out(row):
    assert build(events=[dict(id="e1", device_id="sw", at=at(1)) | row])["events"] == []


# Vantages: who observed each failure


def test_offline_alerts_are_observed_by_the_poller():
    found = build(alerts=[alert("a1", "r2"), alert("a2", "r1"), alert("a3", "r1", 1, "cpu_load")])
    assert vantage(found, POLLER)["devices"] == ["r1", "r2"]


def test_alert_that_is_not_a_failure_gives_no_observer():
    found = build(alerts=[alert("a1", "r1", 0, "cpu_load"), alert("a2", "r1", 0, "link_flapping")])
    assert vantage(found, POLLER)["devices"] == []


def test_agent_reach_alerts_are_observed_by_that_agent_which_may_stay_silent_three_intervals():
    found = build(
        alerts=[alert("a1", "r1", 0, f"agent:{AGENT}:snmp:r1")],
        agents=[agent(interval=300, seen=4)],
    )
    assert found["vantages"] == [
        dict(
            id=str(AGENT),
            devices=["r1"],
            heartbeat_at=at(4),
            gaps=[],
            max_silence_s=900,
            samples_recorded=False,
        ),
        dict(id=POLLER, devices=[], heartbeat_at=at(9.9), gaps=[], max_silence_s=None, watches=[]),
    ]


def test_device_failing_for_the_poller_and_an_agent_has_two_observers():
    found = build(
        alerts=[alert("a1", "r1"), alert("a2", "r1", 0, f"agent:{AGENT}:snmp:r1")],
        agents=[agent()],
    )
    assert vantage(found, POLLER)["devices"] == ["r1"]
    assert vantage(found, str(AGENT))["devices"] == ["r1"]


def test_check_alert_is_observed_by_every_place_the_check_runs_from():
    found = build(
        alerts=[alert("a1", "r1", 0, f"check:{CHECK}")],
        checks=[check(agents=[AGENT, OTHER_AGENT])],
        agents=[agent(), agent(OTHER_AGENT)],
    )
    assert [v["devices"] for v in found["vantages"]] == [["r1"], ["r1"], ["r1"]]
    found = build(
        alerts=[alert("a1", "r1", 0, f"check:{CHECK}")],
        checks=[check(agents=[AGENT], from_server=False)],
        agents=[agent()],
    )
    assert vantage(found, POLLER)["devices"] == []
    assert vantage(found, str(AGENT))["devices"] == ["r1"]


@pytest.mark.parametrize(
    "rows",
    [
        dict(alerts=[alert("a1", "r1", 0, f"agent:{OTHER_AGENT}:snmp:r1")], agents=[agent()]),
        dict(alerts=[alert("a1", "r1", 0, f"check:{UUID(int=5)}")], checks=[check()]),
        dict(alerts=[alert("a1", "r1", 0, f"check:{CHECK}")], checks=[check(agents=[AGENT])]),
        dict(alerts=[alert("a1", "r1"), alert("a2", "r1", 0, "check:gone")]),
    ],
    ids=["agent not read", "check not read", "check from an agent not read", "one of two unknown"],
)
def test_device_with_a_failure_whose_observer_is_not_known_is_listed_under_no_vantage(rows):
    """Then `correlate` cannot call any vantage its only observer."""
    found = build(**rows)
    assert all(v["devices"] == [] for v in found["vantages"])


def test_the_agents_own_alerts_are_not_failures_of_the_device_they_are_pinned_to():
    found = build(
        alerts=[
            alert("a1", "r1", 0, f"agent:{AGENT}:offline"),
            alert("a2", "r1", 0, f"agent:{AGENT}:check:web"),
        ],
        agents=[agent()],
    )
    assert all(v["devices"] == [] for v in found["vantages"])


def test_agent_that_never_reported_has_no_heartbeat():
    found = build(agents=[agent(seen=None)])
    assert vantage(found, str(AGENT))["heartbeat_at"] is None


def test_poller_outages_become_the_pollers_gaps():
    outages = [dict(started_at=at(-30), ended_at=at(-20)), dict(started_at=at(3), ended_at=None)]
    found = build(outages=outages, heartbeat=None)
    assert vantage(found, POLLER) == dict(
        id=POLLER,
        devices=[],
        heartbeat_at=None,
        gaps=[dict(start=at(-30), stop=at(-20)), dict(start=at(3), stop=None)],
        max_silence_s=None,
        watches=[],
    )


def lost_agent(polled):
    devices = [f"r{n:02}" for n in range(40)]
    found = build(
        alerts=[alert(f"a-{d}", d, 5.5, f"agent:{AGENT}:snmp:{d}") for d in devices],
        devices=[device(d, None if d == "r00" else "r00", seen=polled) for d in devices],
        agents=[agent(seen=5, interval=60, targets=devices)],
    )
    found.pop("cut")
    return [(g["kind"], g["root"], g["level"], len(g["members"])) for g in correlate(NOW, **found)]


def test_lost_agent_is_blamed_instead_of_the_devices_only_it_could_see():
    assert lost_agent(polled=None) == [("vantage", str(AGENT), "likely", 40)]


def test_lost_agent_whose_devices_the_poller_still_reaches_is_possible_with_the_conflict():
    assert lost_agent(polled=9) == [("vantage", str(AGENT), "possible", 40)]


# Limits and scope


def test_reaching_a_limit_is_reported_by_name():
    limits = dict(alerts=2, devices=1)
    found = assemble(
        NOW,
        alerts=[alert("a1", "r1"), alert("a2", "r2")],
        devices=[device("r1")],
        checks=[],
        results=[],
        events=[],
        agents=[],
        outages=[],
        readings=[],
        heartbeat=None,
        most=MOST | limits,
    )
    assert found["cut"] == ["alerts", "devices"]


def test_alert_held_by_maintenance_keeps_the_end_of_its_window():
    found = build(alerts=[alert("a1", "r1", held=60), alert("a2", "r2")])
    assert found["alerts"] == [
        dict(id="a1", device_id="r1", metric="offline", fired_at=at(0), held_until=at(60)),
        dict(id="a2", device_id="r2", metric="offline", fired_at=at(0), held_until=None),
    ]


def test_outage_under_a_held_root_reads_planned():
    found = build(
        alerts=[alert("a1", "r1", held=60), alert("a2", "c1", 1), alert("a3", "c2", 1)],
        devices=[
            device("r1", status="offline", seen=0),
            device("c1", "r1", "offline", 1),
            device("c2", "r1", "offline", 1),
        ],
    )
    found.pop("cut")
    (group,) = correlate(NOW, **found)
    assert (group["root"], group["level"]) == ("r1", "planned")
    assert group["planned"] == dict(
        root_held=True, until=at(60), held=["a1"], not_held=["a2", "a3"]
    )


def test_the_alert_statement_judges_maintenance_at_the_time_passed_in():
    sql = " ".join(str(STATEMENTS["alerts"]).split())
    assert "max(w.end_at)" in sql and "AS held_until" in sql
    assert "w.suppress_alerts" in sql
    assert "w.start_at <= :now AND :now < w.end_at" in sql
    assert "NOT IN ('certificate_changed', 'ssh_host_key_changed')" in sql


def test_every_statement_is_a_read_bound_to_one_organization_and_limited():
    assert set(UNSCOPED) == {"heartbeat", "outages"}
    for name, statement in STATEMENTS.items():
        sql = " ".join(str(statement).split())
        assert sql.startswith("SELECT "), name
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|ALTER|DROP|GRANT)\b", sql), name
        assert "now()" not in sql.lower(), name
        tables = re.findall(r"(?:FROM|JOIN) ([a-z_]+) ([a-z])\b", sql)
        assert tables, name
        if name in UNSCOPED:
            assert ":tenant" not in sql
            assert {t for t, _ in tables} <= {"poller_heartbeats", "ingest_gaps"}, name
            continue
        for table, alias in tables:
            assert f"{alias}.tenant_id = :tenant" in sql, (name, table)
        assert "LIMIT :most" in sql, name
    assert "LIMIT :most" in " ".join(str(STATEMENTS["outages"]).split())
    assert "tenant_id IS NULL" in str(STATEMENTS["outages"])


def test_the_module_reads_no_clock_and_no_secret_column():
    source = inspect.getsource(correlation_inputs)
    assert "datetime.now" not in source and "time.time" not in source
    # Whether a credential exists is asked once, as a yes or no. No credential is returned.
    present = re.compile(r"d\.(encrypted_credentials(_transit)?|credential_profile_id) IS NOT NULL")
    for secret in ("digest", "encrypted", "credential", "ip_address", "hostname", "message,"):
        assert secret not in " ".join(
            present.sub("", str(s)) for name, s in STATEMENTS.items() if name != "events"
        ), secret
    assert "digest" not in str(STATEMENTS["events"])
    tree = ast.parse(source)
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not any(m.startswith("app.routers") or m.startswith("app.models") for m in imported)
