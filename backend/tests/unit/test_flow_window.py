"""The time range of a top talkers request, decided from explicit clocks."""

from datetime import UTC, datetime, timedelta

from app.routers.flows import SLACK, WINDOW, window

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
MOMENT = timedelta(microseconds=1)


def test_defaults_to_the_hour_before_now():
    assert window(None, None, NOW, WINDOW) == (NOW - timedelta(hours=1), NOW)
    assert window(None, NOW - WINDOW, NOW, WINDOW) == (NOW - WINDOW - timedelta(hours=1), NOW - WINDOW)  # fmt: skip


def test_the_longest_range_is_accepted_and_nothing_longer_with_both_ends_given():
    assert window(NOW - WINDOW, NOW, NOW, WINDOW) == (NOW - WINDOW, NOW)
    assert window(NOW - WINDOW - MOMENT, NOW, NOW, WINDOW) is None
    old = NOW - timedelta(days=30)
    assert window(old - WINDOW, old, NOW, WINDOW) == (old - WINDOW, old)
    assert window(old - WINDOW - MOMENT, old, NOW, WINDOW) is None


def test_an_open_range_that_began_the_longest_time_before_the_client_asked_is_kept_to_the_limit():
    # The client subtracted the limit from its own clock, a little before the server's.
    for late in (MOMENT, timedelta(seconds=2), SLACK):
        assert window(NOW - WINDOW - late, None, NOW, WINDOW) == (NOW - WINDOW, NOW)
    assert window(NOW - WINDOW - SLACK - MOMENT, None, NOW, WINDOW) is None
    assert SLACK < timedelta(minutes=1)


def test_an_empty_or_reversed_range_is_refused():
    assert window(NOW, NOW, NOW, WINDOW) is None
    assert window(NOW, NOW - MOMENT, NOW, WINDOW) is None
    assert window(NOW + MOMENT, None, NOW, WINDOW) is None
