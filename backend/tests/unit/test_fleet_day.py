"""How a device's day is written down."""

from datetime import UTC, datetime, timedelta

import pytest

from app.services.fleet_day import CELLS, cells, newest_end

NOW = datetime(2026, 1, 2, 12, 7, tzinfo=UTC)


def test_a_day_is_scaled_to_the_devices_own_busiest_quarter_hour():
    day = cells({0: 0, 1: 50, 95: 100}, [])
    assert (len(day), day[0], day[1], day[95]) == (CELLS, "0", "4", "9")
    assert day.count(".") == CELLS - 3


@pytest.mark.parametrize("busy, first", [({}, "."), ({0: 0}, "0")])
def test_no_reading_is_not_the_same_as_no_traffic(busy, first):
    assert cells(busy, [])[0] == first


def test_an_outage_covers_the_traffic_and_stays_inside_the_day():
    day = cells({3: 10, 4: 10}, [(-9, 0), (4, 5), (94, 200)])
    assert day[:7] == "x..9xx."
    assert day[-3:] == ".xx"
    assert len(day) == CELLS


@pytest.mark.parametrize(
    "summarized, end",
    [
        (datetime(2026, 1, 2, 11, 45, tzinfo=UTC), datetime(2026, 1, 2, 12, tzinfo=UTC)),
        # Summaries that are hours behind do not freeze the picture in the past.
        (datetime(2026, 1, 2, 6, tzinfo=UTC), datetime(2026, 1, 2, 11, 30, tzinfo=UTC)),
        (None, datetime(2026, 1, 2, 11, 30, tzinfo=UTC)),
    ],
)
def test_the_day_ends_at_the_newest_summary(summarized, end):
    assert newest_end(NOW, summarized) == end
    assert NOW - end < timedelta(hours=1)
