"""The last healthy half hour of a device, decided from plain rows with the time passed in.

Healthy needs positive evidence: samples through the whole window at the device's own rate.
Silence is never read as health.
"""

import ast
import copy
import inspect
from datetime import UTC, datetime, timedelta

import pytest

from app.services import healthy_state
from app.services.healthy_state import REASONS, SLOWEST, SPAN, WINDOW, decide, newest_snapshot

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def polls(start, stop, every=1.0):
    """A sample every `every` minutes from minute `start` to minute `stop`, both included."""
    step = round(every * 60)
    return [at(start) + timedelta(seconds=n * step) for n in range((stop - start) * 60 // step + 1)]


def alert(fired, resolved=None):
    return dict(fired_at=at(fired), resolved_at=None if resolved is None else at(resolved))


def window(start, stop=None):
    return dict(start_at=at(start), end_at=at(stop))


def gap(start, stop=None):
    return dict(started_at=at(start), ended_at=None if stop is None else at(stop))


def run(before=0, samples=(), alerts=(), maintenance=(), gaps=(), **more):
    return decide(at(before), samples, alerts, maintenance, gaps, **more)


def found(result):
    assert result["reason"] is None, result
    return result["window"]["start"], result["window"]["end"]


# ── healthy ──────────────────────────────────────────────────────────────────────────────────


def test_steady_samples_with_nothing_recorded_against_them_are_healthy():
    result = run(samples=polls(-120, 0))
    assert found(result) == (at(-30), at(0))
    assert result["interval_s"] == 60
    assert result["searched_from"] == at(0) - SPAN


def test_the_window_is_the_latest_one_and_ends_at_the_last_sample_before_the_time():
    assert found(run(before=0.5, samples=polls(-120, 10))) == (at(-30), at(0))


def test_samples_after_the_time_are_not_evidence_for_it():
    assert run(samples=polls(1, 120))["reason"] == "too_little_history"


def test_the_window_ends_when_a_problem_begins():
    """The half hour up to the moment an alert fired is the last healthy state before it."""
    assert found(run(samples=polls(-120, 0), alerts=[alert(-10)])) == (at(-40), at(-10))


def test_an_older_window_is_found_behind_a_resolved_alert():
    result = run(samples=polls(-300, 0), alerts=[alert(-100, -20)])
    assert found(result) == (at(-130), at(-100))


def test_a_window_between_two_problems_must_be_a_whole_half_hour():
    samples = polls(-300, 0)
    tight = run(samples=samples, alerts=[alert(-200, -39), alert(-10)])
    assert found(tight) == (at(-230), at(-200))
    assert found(run(samples=samples, alerts=[alert(-200, -40), alert(-10)])) == (at(-40), at(-10))


def test_the_device_own_rate_is_used_not_a_fixed_one():
    fast = run(samples=polls(-120, 0, every=1 / 6))
    slow = run(samples=polls(-600, 0, every=5))
    assert (fast["interval_s"], slow["interval_s"]) == (10, 300)
    assert found(fast) == found(slow) == (at(-30), at(0))


def test_the_order_of_the_rows_does_not_matter_and_nothing_given_is_altered():
    given = dict(
        samples=polls(-300, 0),
        alerts=[alert(-10), alert(-100, -90)],
        maintenance=[window(-80, -70)],
        gaps=[gap(-150, -140)],
    )
    kept = copy.deepcopy(given)
    forward = run(**given)
    assert run(**{name: rows[::-1] for name, rows in given.items()}) == forward
    assert given == kept
    assert found(forward) == (at(-40), at(-10))


# ── null, one case for each reason ───────────────────────────────────────────────────────────


def test_the_reasons_are_these_four():
    assert REASONS == ("no_status_history", "too_little_history", "gaps", "never_healthy")


CLEAN = polls(-120, 0)
HOLED = [t for t in polls(-600, 0) if (t - T0).total_seconds() // 60 % 20 != 0]
TRUTH = {
    # a kind of device that writes no samples: nothing else is looked at
    "kind writes no samples": (dict(samples=(), sampled_kind=False), "no_status_history"),
    "kind writes no samples, alerts only": (
        dict(samples=(), alerts=[alert(-500, -400)], sampled_kind=False),
        "no_status_history",
    ),
    # too little history
    "no sample at all": (dict(samples=()), "too_little_history"),
    "one sample": (dict(samples=[at(-5)]), "too_little_history"),
    "history shorter than a window": (dict(samples=polls(-29, 0)), "too_little_history"),
    "samples only after the time": (dict(samples=polls(5, 120)), "too_little_history"),
    "samples only before the span": (
        dict(samples=[t - SPAN - WINDOW for t in polls(-120, 0)]),
        "too_little_history",
    ),
    # gaps: collection was never whole for half an hour
    "a missed sample every twenty minutes": (dict(samples=HOLED), "gaps"),
    "a recorded gap over the only history": (dict(samples=CLEAN, gaps=[gap(-200)]), "gaps"),
    "recorded gaps leave no whole window": (
        dict(samples=CLEAN, gaps=[gap(-95, -90), gap(-61, -60), gap(-31, -30), gap(-1)]),
        "gaps",
    ),
    "slower than any supported rate": (dict(samples=polls(-1200, 0, every=20)), "gaps"),
    # never healthy: collection was whole, something was recorded against every window
    "an open alert over everything": (dict(samples=CLEAN, alerts=[alert(-500)]), "never_healthy"),
    "an offline alert that never resolved": (
        dict(samples=CLEAN, alerts=[alert(-115)]),
        "never_healthy",
    ),
    "maintenance over everything": (
        dict(samples=CLEAN, maintenance=[window(-500, 500)]),
        "never_healthy",
    ),
    "alerts and maintenance between them": (
        dict(samples=CLEAN, alerts=[alert(-100, -50)], maintenance=[window(-29, 30)]),
        "never_healthy",
    ),
}


@pytest.mark.parametrize("name", TRUTH)
def test_null_says_why(name):
    given, reason = TRUTH[name]
    result = run(**given)
    assert (result["window"], result["reason"]) == (None, reason)


def test_every_reason_has_a_case():
    assert {reason for _, reason in TRUTH.values()} == set(REASONS)


def test_gaps_are_named_before_problems_when_collection_was_never_whole():
    """An alert over holed samples: the missing collection is the reason, not the alert."""
    assert run(samples=HOLED, alerts=[alert(-700)])["reason"] == "gaps"


# ── silence is never health ──────────────────────────────────────────────────────────────────


def test_no_offline_alert_and_no_samples_is_not_healthy():
    """Nothing recorded against the device, and nothing recorded for it either."""
    assert run(samples=())["window"] is None


@pytest.mark.parametrize("hole", range(-29, 0))
def test_a_window_with_a_missing_stretch_of_samples_is_never_healthy(hole):
    """Two samples missing anywhere inside the latest half hour: the answer is an earlier
    window that ends where the samples stop, never one that spans the hole."""
    samples = [t for t in polls(-120, 0) if t not in (at(hole), at(hole + 1))]
    start, stop = found(run(samples=samples))
    assert stop == at(hole - 1)
    assert not any(start <= t <= stop for t in (at(hole), at(hole + 1)))


def test_one_missed_sample_is_a_hole():
    samples = [t for t in polls(-120, 0) if t != at(-10)]
    assert found(run(samples=samples)) == (at(-41), at(-11))


def test_a_late_sample_within_half_an_interval_is_not_a_hole():
    samples = [t for t in polls(-120, 0) if t != at(-10)] + [at(-10) + timedelta(seconds=29)]
    assert found(run(samples=samples)) == (at(-30), at(0))


@pytest.mark.parametrize("start", range(-31, 1, 5))
def test_a_window_containing_a_recorded_collection_gap_is_never_healthy(start):
    """Samples kept arriving, yet the collector recorded loss: the window is not used."""
    lost = gap(start, start + 2)
    result = run(samples=polls(-240, 0), gaps=[lost])
    begins, ends = found(result)
    assert ends <= lost["started_at"] or begins >= lost["ended_at"]


def test_a_gap_that_is_still_open_covers_everything_after_it():
    assert found(run(samples=polls(-240, 0), gaps=[gap(-50)])) == (at(-80), at(-50))


def test_a_window_only_bracketed_by_samples_is_not_healthy():
    """Samples before and after a silent half hour say nothing about the half hour."""
    samples = polls(-120, -45) + polls(-10, 0)
    assert found(run(samples=samples)) == (at(-75), at(-45))


def test_samples_after_an_alert_do_not_make_its_time_healthy():
    result = run(samples=polls(-120, 0), alerts=[alert(-60, -5)])
    assert found(result) == (at(-90), at(-60))


# ── bounds ───────────────────────────────────────────────────────────────────────────────────


def test_nothing_older_than_the_span_is_used():
    old = [t - SPAN - timedelta(minutes=1) for t in polls(-120, 0)]
    assert run(samples=old + polls(-10, 0))["reason"] == "too_little_history"


def test_a_shortened_read_says_how_far_back_it_looked():
    """When the reader stopped at a row limit, nothing before that point is used or claimed."""
    given = dict(samples=polls(-300, 0), alerts=[alert(-100)])
    assert found(run(**given)) == (at(-130), at(-100))
    result = run(**given, since=at(-120))
    assert (result["reason"], result["searched_from"]) == ("never_healthy", at(-120))
    assert run(**given)["searched_from"] == at(0) - SPAN


def test_the_search_is_never_wider_than_the_span():
    assert run(samples=CLEAN, since=at(0) - SPAN - WINDOW)["searched_from"] == at(0) - SPAN


def test_the_rate_is_never_taken_to_be_slower_than_the_slowest_supported():
    result = run(samples=polls(-1200, 0, every=20))
    assert result["interval_s"] == 1200 > SLOWEST.total_seconds()
    assert result["window"] is None


def test_the_module_imports_only_what_it_needs_and_the_decision_reads_no_clock():
    tree = ast.parse(inspect.getsource(healthy_state))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    assert names <= {"datetime", "statistics", "sqlalchemy"}
    source = inspect.getsource(healthy_state)
    assert ".now(" not in source and "utcnow" not in source and "now()" not in source


# ── the configuration at a time ──────────────────────────────────────────────────────────────


def snapshot(id, minutes):
    return dict(id=id, collected_at=at(minutes))


def test_the_newest_snapshot_at_or_before_the_time_with_its_age():
    rows = [snapshot("a", -5000), snapshot("b", -90), snapshot("c", 0), snapshot("d", 1)]
    assert newest_snapshot(at(0), rows, kept_since=at(-90000)) == dict(
        snapshot_id="c", collected_at=at(0), age_s=0, reason=None
    )
    assert newest_snapshot(at(-1), rows, kept_since=at(-90000)) == dict(
        snapshot_id="b", collected_at=at(-90), age_s=89 * 60, reason=None
    )


def test_a_snapshot_days_older_than_the_time_shows_its_age():
    found = newest_snapshot(at(0), [snapshot("a", -3 * 24 * 60)], kept_since=at(-90000))
    assert found["age_s"] == 3 * 24 * 3600


def test_no_snapshot_before_the_time_says_none_was_taken():
    found = newest_snapshot(at(0), [snapshot("d", 1)], kept_since=at(-90000))
    assert found == dict(snapshot_id=None, collected_at=None, age_s=None, reason="none_before")


def test_a_time_older_than_what_is_kept_says_expired_not_blank():
    found = newest_snapshot(at(-100), [snapshot("d", 1)], kept_since=at(-50))
    assert found == dict(snapshot_id=None, collected_at=None, age_s=None, reason="expired")
