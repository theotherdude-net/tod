"""Incident signatures: what happened and in what order, with nothing that names a customer."""

import ast
import copy
import inspect
import random
import re
import time
from datetime import UTC, datetime, timedelta
from typing import get_args

import pytest

from app.services import signatures
from app.services.checks import Kind
from app.services.signatures import AREAS, CHECK_KINDS, MAX_TOKENS, SIGNALS, signature

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
TOKEN = re.compile(
    r"^(errors_rising|packet_loss|flapping|link_down|device_offline|firmware_change|remote_snmp"
    r"|vantage_lost|speed_drop:[1-9][0-9]{0,6}>[1-9][0-9]{0,6}|downstream_offline:(1|2-5|6-20|21\+)"
    r"|check_failed:[a-z]+|config_change:[a-z-]+)$"
)


def saw(kind, minutes=0, **detail):
    return dict(kind=kind, at=T0 + timedelta(minutes=minutes), **detail)


def sign(*signals):
    return signature(dict(signals=list(signals)))


def test_signals_are_the_twelve_planned_names():
    assert set(SIGNALS) == {
        "errors_rising",
        "speed_drop",
        "packet_loss",
        "flapping",
        "link_down",
        "device_offline",
        "downstream_offline",
        "check_failed",
        "config_change",
        "firmware_change",
        "remote_snmp",
        "vantage_lost",
    }
    assert MAX_TOKENS == 12


def test_cable_example_reads_in_the_order_it_happened():
    assert sign(
        saw("downstream_offline", 9, count=6),
        saw("packet_loss", 5),
        saw("errors_rising", 0),
        saw("speed_drop", 3, from_mbps=1000, to_mbps=100),
    ) == ["errors_rising", "speed_drop:1000>100", "packet_loss", "downstream_offline:6-20"]


def test_nothing_seen_is_an_empty_signature():
    assert sign() == []
    assert signature({}) == []


def test_repeated_signal_keeps_its_first_time_only():
    assert sign(
        saw("flapping", 4), saw("packet_loss", 2), saw("flapping", 1), saw("packet_loss", 9)
    ) == ["flapping", "packet_loss"]


def test_signals_at_the_same_time_are_ordered_by_token():
    assert sign(saw("packet_loss"), saw("flapping"), saw("device_offline")) == [
        "device_offline",
        "flapping",
        "packet_loss",
    ]


def test_at_most_twelve_tokens_and_the_earliest_are_kept():
    plain = [k for k in SIGNALS if k not in ("speed_drop", "downstream_offline")]
    rows = [saw(k, n, check_kind="ping", area="ip") for n, k in enumerate(plain)]
    rows += [saw("config_change", 20 + n, area=area) for n, area in enumerate(AREAS[:6])]
    tokens = sign(*rows)
    assert len(tokens) == 12
    assert tokens[:10] == [
        "errors_rising",
        "packet_loss",
        "flapping",
        "link_down",
        "device_offline",
        "check_failed:ping",
        "config_change:ip",
        "firmware_change",
        "remote_snmp",
        "vantage_lost",
    ]
    assert all(token.startswith("config_change:") for token in tokens[10:])
    assert tokens == sign(*rows[::-1])


@pytest.mark.parametrize(
    ("count", "bucket"),
    [(1, "1"), (2, "2-5"), (5, "2-5"), (6, "6-20"), (20, "6-20"), (21, "21+"), (4000, "21+")],
)
def test_downstream_offline_is_a_range_never_a_count(count, bucket):
    assert sign(saw("downstream_offline", count=count)) == [f"downstream_offline:{bucket}"]


@pytest.mark.parametrize("count", [0, -1, None, "6", 2.5, True])
def test_downstream_offline_without_a_real_count_says_nothing(count):
    assert sign(saw("downstream_offline", count=count)) == []
    assert sign(dict(kind="downstream_offline", at=T0)) == []


def test_growing_outage_is_one_token_at_its_first_time_with_its_largest_range():
    assert sign(
        saw("downstream_offline", 1, count=1),
        saw("packet_loss", 2),
        saw("downstream_offline", 3, count=4),
        saw("downstream_offline", 5, count=30),
        saw("downstream_offline", 6, count=7),
    ) == ["downstream_offline:21+", "packet_loss"]


def test_each_distinct_speed_drop_is_a_token():
    assert sign(
        saw("speed_drop", 0, from_mbps=1000, to_mbps=100),
        saw("speed_drop", 1, from_mbps=100, to_mbps=10),
        saw("speed_drop", 2, from_mbps=1000, to_mbps=100),
    ) == ["speed_drop:1000>100", "speed_drop:100>10"]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (100, 1000),
        (100, 100),
        (1000, 0),
        (-1000, 100),
        (None, 100),
        (1000, None),
        ("1000", "100"),
        (1000.5, 100),
        (True, False),
        (2, True),
        (10_000_000, 100),
        ("192.0.2.1", "198.51.100.7"),
    ],
)
def test_speed_drop_without_two_whole_falling_speeds_says_nothing(before, after):
    assert sign(saw("speed_drop", from_mbps=before, to_mbps=after)) == []


def test_check_failed_names_the_kind_of_check_only():
    assert CHECK_KINDS == get_args(Kind)
    for kind in CHECK_KINDS:
        assert sign(saw("check_failed", check_kind=kind)) == [f"check_failed:{kind}"]


@pytest.mark.parametrize("kind", [None, "", "smtp", "HTTP", "http://203.0.113.9/", 7, ["http"]])
def test_check_failed_of_an_unlisted_kind_is_other(kind):
    assert sign(saw("check_failed", check_kind=kind)) == ["check_failed:other"]
    assert sign(dict(kind="check_failed", at=T0)) == ["check_failed:other"]


def test_config_change_names_the_top_section_only():
    assert sign(saw("config_change", area="ip/firewall/filter")) == ["config_change:ip"]
    assert sign(saw("config_change", area="/ip firewall filter")) == ["config_change:ip"]
    assert sign(saw("config_change", area="System/Identity")) == ["config_change:system"]
    assert sign(
        saw("config_change", 0, area="ip/address"), saw("config_change", 1, area="ip/route")
    ) == ["config_change:ip"]
    for area in AREAS:
        assert sign(saw("config_change", area=area)) == [f"config_change:{area}"]


@pytest.mark.parametrize(
    "area",
    [None, "", "core-router-1", "192.0.2.1", "2001:db8::1", "acme/ip", 7, ["ip"], "ip\n/system"],
)
def test_config_change_in_an_unlisted_section_is_other(area):
    assert sign(saw("config_change", area=area)) == ["config_change:other"]
    assert sign(dict(kind="config_change", at=T0)) == ["config_change:other"]


@pytest.mark.parametrize(
    "row",
    [
        dict(kind="cpu_high", at=T0),
        dict(kind="link_down:ether5", at=T0),
        dict(kind="gateway.example", at=T0),
        dict(kind=None, at=T0),
        dict(kind=["flapping"], at=T0),
        dict(at=T0),
        dict(kind="flapping"),
        dict(kind="flapping", at=None),
    ],
)
def test_unknown_signal_or_one_without_a_time_says_nothing(row):
    assert sign(row) == []


HOSTILE = ["gateway.example", "192.0.2.1", "2001:db8::1", "Acme Corp", "public", "s3cret\x1b[0m"]


def test_no_name_or_address_can_reach_a_token():
    rows = []
    for n, text in enumerate(HOSTILE):
        extra = dict(hostname=text, address=text, device=text, site=text, message=text, id=text)
        rows += [
            saw("check_failed", n, check_kind=text, **extra),
            saw("config_change", n, area=text, **extra),
            saw("speed_drop", n, from_mbps=text, to_mbps=text, **extra),
            saw("downstream_offline", n, count=text, **extra),
            saw("link_down", n, port=text, **extra),
            saw(text, n, **extra),
            saw(f"flapping:{text}", n, **extra),
        ]
    tokens = signature(dict(signals=rows, title=HOSTILE[0], root_device=HOSTILE[1]))
    assert tokens == ["check_failed:other", "config_change:other", "link_down"]
    assert not any(text.lower() in token for text in HOSTILE for token in tokens)


def everything():
    rows = [saw(kind, n, check_kind="dns", area="routing") for n, kind in enumerate(SIGNALS)]
    rows += [
        saw("speed_drop", 2.5, from_mbps=1000, to_mbps=100),
        saw("speed_drop", 2.5, from_mbps=10000, to_mbps=1000),
        saw("downstream_offline", 1.5, count=3),
        saw("downstream_offline", 30, count=40),
        saw("check_failed", 0.5, check_kind="http"),
        saw("config_change", 0.5, area="smuggled-name"),
    ]
    return rows


def test_every_token_has_the_planned_grammar():
    tokens = sign(*everything())
    assert len(tokens) == len(set(tokens)) == 12
    for token in tokens:
        assert TOKEN.match(token), token
        assert token.split(":")[0] in SIGNALS


def test_shuffled_signals_give_the_identical_signature():
    expected = sign(*everything())
    shuffle = random.Random(10).shuffle
    for _ in range(50):
        rows = everything()
        shuffle(rows)
        assert sign(*rows) == expected


def test_input_is_not_changed():
    incident = dict(signals=everything())
    before = copy.deepcopy(incident)
    signature(incident)
    assert incident == before


def test_pure_and_without_a_tenant():
    assert list(inspect.signature(signature).parameters) == ["incident"]
    tree = ast.parse(inspect.getsource(signatures))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom)]


def test_bounds_a_hundred_thousand_signals_still_give_twelve_tokens():
    rows = [
        saw("speed_drop", n / 100, from_mbps=n % 9000 + 2, to_mbps=n % 9000 + 1)
        for n in range(100_000)
    ]
    started = time.perf_counter()
    tokens = sign(*rows)
    seconds = time.perf_counter() - started
    print(f"signature: 100,000 signals, 9,000 distinct, {len(tokens)} tokens in {seconds:.3f} s")
    assert tokens == [f"speed_drop:{n + 2}>{n + 1}" for n in range(12)]
    assert seconds < 5
