"""The verdict over several places: a silent place never makes a failure by itself."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.services.checks import verdict

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
A, B = UUID(int=1), UUID(int=2)


def check(**more):
    return (
        dict(interval_s=60, from_server=True, agents=[A, B], failing_after=2, min_vantages=2) | more
    )


def runs(place, states, step=60, age=10):
    """Results for one place, newest first, one per interval."""
    return [
        dict(vantage_id=place, at=NOW - timedelta(seconds=age + n * step), state=s)
        for n, s in enumerate(states)
    ]


def state(c, *results):
    return verdict(c, [r for group in results for r in group], NOW)


@pytest.mark.parametrize(
    "server,a,b,want,failing,passing,silent",
    [
        # (newest first) every place answers
        ("ok ok", "ok ok", "ok ok", "passing", [], ["server", A, B], []),
        ("fail fail", "fail fail", "ok ok", "failing", ["server", A], [B], []),
        ("fail fail", "fail fail", "fail fail", "failing", ["server", A, B], [], []),
        # one place fails: named, but below the two that are required
        ("ok ok", "fail fail", "ok ok", "partial", [A], ["server", B], []),
        # a single failure is not yet failing_after in a row
        ("fail ok", "fail ok", "fail ok", "passing", [], ["server", A, B], []),
        ("ok fail fail", "ok fail fail", "ok ok", "passing", [], ["server", A, B], []),
        # a place that could not run the check says nothing about the target
        ("error error", "error error", "ok ok", "passing", [], [B], ["server", A]),
        ("unsupported", "fail fail", "ok ok", "partial", [A], [B], ["server"]),
        ("error", "fail fail", "error", "partial", [A], [], ["server", B]),
        ("error fail fail", "fail fail", "fail fail", "failing", [A, B], [], ["server"]),
        # an error between failures breaks the run of failures
        ("fail error fail", "fail fail", "ok", "partial", [A], ["server", B], []),
        # nothing heard from two places: one failing place is never a failure by itself
        ("", "fail fail", "", "partial", [A], [], ["server", B]),
        ("", "", "", "unknown", [], [], ["server", A, B]),
        ("error", "unsupported", "", "unknown", [], [], ["server", A, B]),
    ],
)
def test_truth_table(server, a, b, want, failing, passing, silent):
    got = state(check(), runs(None, server.split()), runs(A, a.split()), runs(B, b.split()))
    assert (got["state"], got["failing"], got["passing"], got["silent"]) == (
        want, failing, passing, silent,
    )  # fmt: skip


def test_one_place_is_enough_when_one_is_asked_for():
    c = check(agents=[], min_vantages=1)
    assert state(c, runs(None, ["fail", "fail"]))["state"] == "failing"
    assert state(c, runs(None, ["fail"]))["state"] == "passing"
    assert state(c, runs(None, ["error"]))["state"] == "unknown"
    assert state(check(min_vantages=1), runs(A, ["fail", "fail"]))["state"] == "failing"


def test_old_results_are_not_fresh():
    c = check(agents=[], min_vantages=1)
    # Three intervals is the limit. Past it the place is silent, whatever it last said.
    assert state(c, runs(None, ["fail", "fail"], age=180))["state"] == "failing"
    stale = state(c, runs(None, ["fail", "fail"], age=181))
    assert (stale["state"], stale["silent"]) == ("unknown", ["server"])
    assert state(c, runs(None, ["ok"], age=181))["state"] == "unknown"
    # A result stamped in the future is not trusted as fresh evidence either.
    ahead = [dict(vantage_id=None, at=NOW + timedelta(seconds=120), state="fail")] * 2
    assert state(c, ahead)["state"] == "unknown"


def test_places_the_check_does_not_use_are_ignored_and_order_does_not_matter():
    c = check(from_server=False, agents=[A], min_vantages=1)
    mixed = runs(A, ["ok", "fail"]) + runs(B, ["fail", "fail"]) + runs(None, ["fail", "fail"])
    got = verdict(c, list(reversed(mixed)), NOW)
    assert (got["state"], got["passing"], got["failing"], got["silent"]) == ("passing", [A], [], [])
    assert set(got["by_vantage"]) == {A}
    assert got["by_vantage"][A] == dict(
        state="ok", at=NOW - timedelta(seconds=10), failures=0, latency_ms=None, since=None
    )
    failing = verdict(c, runs(A, ["fail", "fail", "fail", "ok"]), NOW)
    assert failing["by_vantage"][A]["failures"] == 3
    assert verdict(c, [], NOW)["by_vantage"][A] == dict(
        state=None, at=None, failures=0, latency_ms=None, since=None
    )


def test_a_failing_place_says_since_when_and_a_passing_one_does_not():
    c = check(agents=[A], min_vantages=1)
    got = state(c, runs(None, ["fail", "fail", "fail", "ok", "fail"]), runs(A, ["ok", "fail"]))
    # The run of failures began with the oldest of the three newest results.
    assert got["by_vantage"]["server"]["since"] == NOW - timedelta(seconds=130)
    assert got["by_vantage"][A]["since"] is None
    assert got["since"] == NOW - timedelta(seconds=130)
    assert state(c, runs(None, ["ok"]), runs(A, ["ok"]))["since"] is None
    # Two failing places: the state began when the first of them began to fail.
    both = state(c, runs(None, ["fail", "fail"]), runs(A, ["fail", "fail", "fail"]))
    assert both["since"] == NOW - timedelta(seconds=130)
