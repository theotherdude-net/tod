"""Which earlier repairs are offered for an incident, and in what order."""

import copy
import random
from datetime import UTC, datetime, timedelta

from app.services.signatures import signature
from app.services.similar_incidents import MIN_SHARED, MOST, rank

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
CRC = ["errors_rising", "speed_drop:1000>100", "packet_loss", "downstream_offline:6-20"]


def incident(id, tokens, device="switch", site="north", days=10, **more):
    return dict(
        id=id,
        signature=list(tokens),
        device_id=device,
        site_id=site,
        at=T0 - timedelta(days=days),
        **more,
    )


def now(tokens=CRC, **change):
    return incident("current", tokens, days=0) | change


def ids(found):
    return [row["id"] for row in found]


def test_the_cable_fault_seen_before_ranks_first():
    saw = [
        dict(kind="errors_rising"),
        dict(kind="speed_drop", from_mbps=1000, to_mbps=100),
        dict(kind="packet_loss"),
        dict(kind="downstream_offline", count=6),
    ]
    signals = [row | dict(at=T0 + timedelta(minutes=n)) for n, row in enumerate(saw)]
    tokens = signature(dict(signals=signals))
    assert tokens == CRC

    cable = incident(
        "cable", CRC, days=40, resolution="Replaced the cable.", author_role="operator"
    )
    half = incident("half", ["errors_rising", "packet_loss"], days=2)
    power = incident("power", ["device_offline", "downstream_offline:6-20"], days=1)
    found = rank(now(tokens), [power, half, cable])

    assert ids(found) == ["cable", "half"]
    assert found[0] == cable | dict(shared=CRC, lacks=[])
    assert found[1]["shared"] == ["errors_rising", "packet_loss"]
    assert found[1]["lacks"] == ["speed_drop:1000>100", "downstream_offline:6-20"]


def test_one_token_in_common_is_not_enough():
    assert MIN_SHARED == 2
    assert rank(now(), [incident("a", ["errors_rising", "device_offline"])]) == []
    assert rank(now(["errors_rising"]), [incident("a", ["errors_rising"])]) == []
    assert rank(now([]), [incident("a", [])]) == []


def test_tokens_are_compared_whole():
    """A text search would find "speed_drop:2500>100" inside "speed_drop:2500>1000"."""
    current = now(["errors_rising", "speed_drop:2500>100"])
    assert rank(current, [incident("a", ["errors_rising", "speed_drop:2500>1000"])]) == []


def test_more_in_common_beats_a_longer_run_the_same_device_and_a_newer_date():
    wide = incident("wide", CRC[::-1], device="other", site="south", days=300)
    narrow = incident("narrow", CRC[:3], days=1)
    assert ids(rank(now(), [narrow, wide])) == ["wide", "narrow"]


def test_the_longer_unbroken_run_in_the_same_order_comes_first():
    ordered = incident("ordered", CRC[:3], device="other", site="south", days=300)
    broken = incident("broken", [CRC[0], "flapping", CRC[1], "link_down", CRC[2]], days=1)
    reversed_ = incident("reversed", CRC[2::-1], days=1)
    assert ids(rank(now(), [reversed_, broken, ordered])) == ["ordered", "broken", "reversed"]


def test_then_the_same_device_then_the_same_site_then_the_newer_then_the_id():
    def like(id, **change):
        return incident(id, CRC, **change)

    rows = [
        like("b-old", device="other", site="south", days=20),
        like("a-old", device="other", site="south", days=20),
        like("new", device="other", site="south", days=5),
        like("site", device="other", site="north", days=90),
        like("device", device="switch", site="south", days=200),
    ]
    assert ids(rank(now(), rows)) == ["device", "site", "new", "a-old", "b-old"]


def test_an_unknown_device_or_site_is_not_the_same_one():
    rows = [
        incident("nowhere", CRC, device=None, site=None, days=30),
        incident("elsewhere", CRC, device="other", site="south", days=20),
    ]
    assert ids(rank(now(device_id=None, site_id=None), rows)) == ["elsewhere", "nowhere"]


def test_the_incident_itself_is_never_offered():
    assert rank(now(), [incident("current", CRC)]) == []


def test_one_entry_for_each_incident_its_newest_resolution():
    rows = [
        incident("a", CRC, days=9, resolution="Reseated it."),
        incident("a", CRC, days=3, resolution="Replaced the cable."),
    ]
    assert [row["resolution"] for row in rank(now(), rows)] == ["Replaced the cable."]


def test_at_most_five_are_kept():
    assert MOST == 5
    rows = [incident(f"i{n}", CRC, days=n) for n in range(200)]
    assert ids(rank(now(), rows)) == ["i0", "i1", "i2", "i3", "i4"]


def test_the_same_rows_in_any_order_give_the_same_answer_and_are_not_changed():
    rows = [incident(f"i{n % 9}", CRC[: 2 + n % 3], days=n % 4) for n in range(40)]
    current = now()
    before = copy.deepcopy((current, rows))
    expected = rank(current, rows)
    assert (current, rows) == before
    shuffle = random.Random(10).shuffle
    for _ in range(20):
        shuffle(rows)
        assert rank(current, rows) == expected
