"""Link health rules over supplied samples, and the shapes both poller generations send."""

import json
import random
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import alert_evaluator, link_health, metrics_subscriber
from app.services.link_health import Measure, delta, findings, link_downs, measures, metrics

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def at(minutes_ago, seconds=0):
    return NOW - timedelta(minutes=minutes_ago, seconds=seconds)


def series(name="ether1", start=14, step=1, **columns):
    """One sample per step, oldest first. Each keyword is that column's readings."""
    (count,) = {len(values) for values in columns.values()}
    return [
        dict(
            {key: values[i] for key, values in columns.items()},
            time=at(start - i * step),
            interface=name,
        )
        for i in range(count)
    ]


def value(found, kind, subject="ether1"):
    return next((m.value for m in found if (m.kind, m.subject) == (kind, subject)), None)


def test_delta_is_unknown_after_a_reset_and_never_negative():
    assert delta(5, 9) == 4
    assert delta(5, 5) == 0
    assert delta(9, 5) is None
    assert delta(None, 5) is None
    assert delta(5, None) is None
    # A reboot: the counter climbed past its old value, but the device restarted in between.
    assert delta(5, 9, 86400, 120) is None
    assert delta(5, 9, 100, 160) == 4
    # Uptime missing on one side leaves the counters to speak for themselves.
    assert delta(5, 9, None, 160) == 4


def test_a_flap_between_polls_is_caught_by_the_counter():
    # The port is up at every poll. Only the counter shows it went down three times.
    samples = series(link_downs=[4, 4, 5, 7, 7], oper_up=[True] * 5)
    assert value(measures(samples, [], NOW), "flapping") == 3
    assert findings(samples, [], NOW) == [Measure("flapping", "ether1", 3)]
    assert value(measures(series(link_downs=[4, 4, 5, 6]), [], NOW), "flapping") == 2
    assert findings(series(link_downs=[4, 4, 5, 6]), [], NOW) == []


def test_a_counter_reset_is_unknown_for_that_interval_never_a_spike():
    # 900 link-downs, then the counter restarts at 1 and counts one more.
    samples = series(link_downs=[900, 900, 1, 2], rx_errors=[5000, 5000, 0, 0])
    found = measures(samples, [], NOW)
    assert value(found, "flapping") == 1
    assert value(found, "errors_rising") == 0
    assert findings(samples, [], NOW) == []


def test_a_32_bit_wrap_is_unknown_and_breaks_a_run_of_rising_errors():
    top = 2**32
    wrapped = series(rx_errors=[top - 30, top - 20, top - 10, 5, 15, 25])
    # Two rising intervals on each side of the wrap. The wrap itself is not an interval of 35.
    assert value(measures(wrapped, [], NOW), "errors_rising") == 2
    assert findings(wrapped, [], NOW) == []
    steady = series(rx_errors=[top - 40, top - 30, top - 20, top - 10])
    assert findings(steady, [], NOW) == [Measure("errors_rising", "ether1", 3)]


def test_a_reboot_is_unknown_even_when_counters_climb_past_their_old_values():
    samples = series(
        link_downs=[1, 1, 4, 4],
        rx_errors=[1, 2, 9, 10],
        uptime_s=[86400, 86460, 30, 90],
    )
    found = measures(samples, [], NOW)
    assert value(found, "flapping") == 0
    assert value(found, "errors_rising") == 1
    assert findings(samples, [], NOW) == []
    # The same counters with no restart are three link-downs.
    assert value(measures(series(link_downs=[1, 1, 4, 4]), [], NOW), "flapping") == 3


def test_a_missing_field_is_unknown_and_never_zero():
    # No reading at all: nothing can be said about this interface.
    bare = series(link_downs=[None] * 4, rx_errors=[None] * 4, speed_mbps=[None] * 4)
    assert measures(bare, [], NOW) == []
    # A poll that lost the field splits the run. It is not a poll with zero errors.
    gap = series(rx_errors=[1, 2, None, 4, 5, 6])
    assert value(measures(gap, [], NOW), "errors_rising") == 2
    # Samples from a poller that sends no health readings have none of the keys.
    assert measures([dict(time=at(1), interface="ether1")], [], NOW) == []
    assert metrics([]) == {"link_flapping": 0}


def test_errors_must_rise_in_three_consecutive_intervals():
    assert findings(series(rx_errors=[0, 1, 2, 3]), [], NOW) == [
        Measure("errors_rising", "ether1", 3)
    ]
    assert findings(series(rx_errors=[0, 1, 2, 2, 3, 4]), [], NOW) == []
    assert findings(series(tx_errors=[0, 1, 2, 3]), [], NOW) == [
        Measure("errors_rising", "ether1", 3)
    ]
    # Frame check errors count when the device gives no error totals.
    assert value(measures(series(fcs_errors=[0, 1, 2, 3]), [], NOW), "errors_rising") == 3


def test_errors_below_one_in_ten_thousand_packets_do_not_count_when_packets_are_known():
    busy = series(rx_errors=[0, 1, 2, 3], rx_packets=[0, 100_000, 200_000, 300_000])
    assert value(measures(busy, [], NOW), "errors_rising") == 0
    # Exactly 0.01% is not above it.
    edge = series(rx_errors=[0, 1, 2, 3], rx_packets=[0, 10_000, 20_000, 30_000])
    assert value(measures(edge, [], NOW), "errors_rising") == 0
    bad = series(rx_errors=[0, 2, 4, 6], rx_packets=[0, 10_000, 20_000, 30_000])
    assert value(measures(bad, [], NOW), "errors_rising") == 3
    # A packet counter that restarted is unknown, so the errors stand by themselves.
    reset = series(rx_errors=[0, 1, 2, 3], rx_packets=[900_000, 5, 3, 1])
    assert value(measures(reset, [], NOW), "errors_rising") == 3


def trap(minutes_ago, seconds=0, interface="ether1"):
    return dict(at=at(minutes_ago, seconds), source="trap", interface=interface)


def log(minutes_ago, seconds=0, interface="ether1"):
    return dict(at=at(minutes_ago, seconds), source="syslog", interface=interface)


def test_one_trap_and_one_log_for_the_same_link_down_count_once():
    pairs = [trap(9), log(9, -1), trap(6), log(6, 2), trap(3, 4), log(3)]
    assert link_downs(pairs, NOW) == {"ether1": 3}
    assert findings([], pairs, NOW) == [Measure("flapping", "ether1", 3)]
    # Two pairs are two events, not four.
    assert link_downs(pairs[:4], NOW) == {"ether1": 2}
    assert findings([], pairs[:4], NOW) == []
    # A trap whose interface number has no known name pairs with the log beside it.
    assert link_downs([trap(9, interface=None), log(9, 1)], NOW) == {"ether1": 1}


def test_events_that_do_not_match_stay_separate():
    # Another interface, and the same interface half a minute later.
    assert link_downs([trap(9), log(9, 1, "ether2"), log(8, 30)], NOW) == {
        "ether1": 2,
        "ether2": 1,
    }
    # Two logs beside one trap: one pair and one more event.
    assert link_downs([trap(9), log(9, 1), log(9, 2)], NOW) == {"ether1": 2}
    # Events older than the window, or later than now, are not counted.
    assert link_downs([trap(16), log(-1)], NOW) == {}
    assert link_downs([trap(9, interface=None)], NOW) == {"": 1}


@pytest.mark.parametrize(
    ("median", "speed", "finding"),
    [
        (1000, 999, None),  # 0.1 percent: a reported rate that moves a little is no finding
        (1000, 901, None),  # 9.9 percent
        (1000, 900, 10.0),  # exactly the limit
        (10_000, 9_000, 10.0),  # one member lost from a bundle of ten
        (1000, 100, 90.0),  # a gigabit port that came up at 100
    ],
)
def test_a_speed_drop_is_a_finding_from_ten_percent_below_the_median(median, speed, finding):
    samples = series(speed_mbps=[median, speed], oper_up=[True, True])
    assert value(findings(samples, [], NOW, medians={"ether1": median}), "speed_drop") == finding
    # The measure is stated either way, so a rule an operator made stricter still sees it.
    assert value(measures(samples, [], NOW, medians={"ether1": median}), "speed_drop") > 0


def test_the_rule_every_organization_starts_with_is_the_finding():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[2] / "alembic/versions/079_link_health.py"
    spec = importlib.util.spec_from_file_location("link_health_079", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert "('Link Speed Drop','link_speed_drop','gte',10)" in migration.RULES
    assert link_health.FINDING["speed_drop"] == 10


def test_events_and_the_counter_report_the_same_link_downs_once():
    samples = series(link_downs=[0, 1, 2, 3])
    events = [trap(13), log(13), trap(12), log(12), trap(11), log(11)]
    assert findings(samples, events, NOW) == [Measure("flapping", "ether1", 3)]


def test_speed_below_the_median_of_the_previous_day():
    now_100 = series(speed_mbps=[1000, 100], oper_up=[True, True])
    assert findings(now_100, [], NOW, medians={"ether1": 1000}) == [
        Measure("speed_drop", "ether1", 90.0)
    ]
    assert value(measures(now_100, [], NOW, medians={"ether1": 100}), "speed_drop") == 0
    # No median yet, or no speed stated: unknown, not "no drop".
    assert value(measures(now_100, [], NOW), "speed_drop") is None
    assert measures(series(speed_mbps=[None, None]), [], NOW, medians={"ether1": 1000}) == []
    # A port that is down has no negotiated speed to compare.
    down = series(speed_mbps=[1000, 10], oper_up=[True, False])
    assert value(measures(down, [], NOW, medians={"ether1": 1000}), "speed_drop") is None


def test_packet_loss_needs_three_runs_at_five_percent_from_supplied_samples():
    def run(minutes_ago, pct, check="c1"):
        return dict(at=at(minutes_ago), check=check, loss_pct=pct)

    lossy = [run(9, 5.0), run(6, 40.0), run(3, 100.0), run(2, 4.9), run(1, None)]
    assert findings([], [], NOW, loss=lossy) == [Measure("packet_loss", "c1", 3)]
    assert findings([], [], NOW, loss=lossy[1:]) == []
    assert value(measures([], [], NOW, loss=[run(20, 100.0)]), "packet_loss", "c1") is None
    # No samples supplied: the metric is absent, never zero.
    assert "link_packet_loss" not in metrics(measures(series(link_downs=[0, 3]), [], NOW))


def test_the_same_input_in_any_order_gives_the_same_answer():
    samples = (
        series(link_downs=[0, 1, 2, 3], rx_errors=[0, 1, 2, 3], speed_mbps=[1000, 1000, 1000, 100])
        + series("ether2", link_downs=[0, 0, 0, 5])
        + series("ether10", rx_errors=[0, 1, 2, 3])
    )
    events = [trap(9), log(9, 1), log(9, 2, "ether2"), trap(4, interface=None), log(4, -3)]
    medians = {"ether1": 1000}
    want = measures(samples, events, NOW, medians=medians)
    assert [(m.kind, m.subject) for m in want] == sorted((m.kind, m.subject) for m in want)
    shuffled = random.Random(3)
    for _ in range(20):
        shuffled.shuffle(samples)
        shuffled.shuffle(events)
        assert measures(samples, events, NOW, medians=medians) == want


def test_alert_metrics_take_the_worst_interface_and_leave_unknown_kinds_out():
    samples = (
        series(link_downs=[0, 0, 0, 1], rx_errors=[0, 1, 2, 3], speed_mbps=[1000] * 3 + [100])
        + series("ether2", link_downs=[0, 4])
        + series("ether3", speed_mbps=[1000, 500])
    )
    found = measures(samples, [], NOW, medians={"ether1": 1000, "ether3": 1000})
    assert metrics(found) == {
        "link_flapping": 4,
        "link_errors_rising": 3,
        "link_speed_drop": 90.0,
    }
    # Nothing known about errors or speed: only the count of observed link-downs is stated.
    assert metrics(measures(series(link_downs=[2, 2]), [], NOW)) == {"link_flapping": 0}
    assert set(link_health.METRICS) == {
        "link_flapping",
        "link_errors_rising",
        "link_speed_drop",
        "link_packet_loss",
    }


# What an SNMP poll with the built-in interface columns sends: link state and speed only.
SNMP = {"name": "port1", "rx_bytes": 10, "tx_bytes": 20, "running": True, "type": "ether",
        "oper_up": True, "speed_mbps": 1000}  # fmt: skip


def test_a_device_that_states_link_and_speed_only_has_unknown_errors_drops_and_link_downs():
    (row,) = metrics_subscriber._health_rows([SNMP])
    assert {k for k, v in row.items() if v is not None} == {"interface", "oper_up", "speed_mbps"}
    samples = [dict(row, time=at(m), uptime_s=None) for m in (3, 2, 1, 0)]
    found = measures(samples, [], NOW, medians={"port1": 1000})
    # No link-down, error or packet reading: neither kind has a value, not even zero.
    assert found == [Measure("speed_drop", "port1", 0)]
    # A rule on errors has no metric to meet or to clear. Link-downs are counted from
    # the events as well, and none were received.
    assert metrics(found) == {"link_flapping": 0, "link_speed_drop": 0}
    (item,) = link_health.report(samples, [], NOW, medians={"port1": 1000})["items"]
    assert [item[k] for k in ("errors", "fcs_errors", "drops", "link_downs")] == [None] * 4
    assert (item["oper_up"], item["speed_mbps"], item["findings"]) == (True, 1000, [])
    assert item["measures"] == {"speed_drop": 0}


def test_samples_outside_the_window_are_ignored():
    old = series(start=40, link_downs=[0, 9, 18, 27])
    assert measures(old, [], NOW) == []
    future = [dict(time=NOW + timedelta(minutes=1), interface="ether1", link_downs=99)]
    assert value(measures(series(link_downs=[0, 1]) + future, [], NOW), "flapping") == 1


# --- what the subscriber stores from each poller generation -------------------


@pytest.fixture(autouse=True)
def memory(monkeypatch):
    """What was stored last is remembered in Redis. Each test starts with nothing remembered."""
    kept = Memory()
    monkeypatch.setattr(alert_evaluator, "_get_redis", AsyncMock(return_value=kept))
    return kept


EVENT = {
    "tenant_id": "11111111-1111-1111-1111-111111111111",
    "device_id": "22222222-2222-2222-2222-222222222222",
    "collected_at": "2026-12-24T12:00:00Z",
}
OLD = {"name": "ether1", "rx_bytes": 1, "tx_bytes": 2, "running": True, "type": "ether"}


def health_calls(session):
    return [
        call.args[1]
        for call in session.execute.await_args_list
        if "interface_health" in str(call.args[0])
    ]


async def test_an_older_poller_stores_counters_and_no_health_rows():
    session = AsyncMock()
    await metrics_subscriber._insert_interface_metrics(
        session, {**EVENT, "interfaces": [OLD, dict(OLD, name="ether2", index=2)]}
    )
    assert health_calls(session) == []
    assert any("interface_metrics" in str(c.args[0]) for c in session.execute.await_args_list)


async def test_a_newer_poller_stores_every_health_row_in_one_statement():
    session = AsyncMock()
    interfaces = [
        dict(OLD, oper_up=True, rx_errors=3, tx_errors=0, link_downs=6, rx_packets=7),
        dict(OLD, name="ether2", oper_up=False, speed_mbps=1000, fcs_errors=1),
        dict(OLD, name="bridge1"),
    ] + [dict(OLD, name=f"vlan{i}", rx_drops=i, tx_drops=i) for i in range(300)]
    await metrics_subscriber._insert_interface_metrics(
        session, {**EVENT, "uptime": "1d2h3m4s", "interfaces": interfaces}
    )
    (params,) = health_calls(session)
    assert (params["tenant_id"], params["device_id"]) == (EVENT["tenant_id"], EVENT["device_id"])
    rows = json.loads(params["rows"])
    # An interface with no reading gets no row.
    assert len(rows) == 302 and all(r["interface"] != "bridge1" for r in rows)
    assert rows[0] == {
        "interface": "ether1",
        "oper_up": True,
        "speed_mbps": None,
        "rx_errors": 3,
        "tx_errors": 0,
        "fcs_errors": None,
        "rx_drops": None,
        "tx_drops": None,
        "link_downs": 6,
        "rx_packets": 7,
        "tx_packets": None,
    }
    assert rows[1]["oper_up"] is False and rows[1]["speed_mbps"] == 1000
    assert params["uptime_s"] == 93784


@pytest.mark.parametrize(
    "reading",
    [-1, 2**63, 1.5, "7", True, [], {}],
)
async def test_a_reading_that_is_not_a_count_is_stored_as_unknown(reading):
    session = AsyncMock()
    await metrics_subscriber._insert_interface_metrics(
        session,
        {
            **EVENT,
            "uptime": 5,
            "interfaces": [dict(OLD, rx_errors=reading, link_downs=4, oper_up="yes")],
        },
    )
    (params,) = health_calls(session)
    assert json.loads(params["rows"]) == [
        {
            "interface": "ether1",
            "oper_up": None,
            "speed_mbps": None,
            "rx_errors": None,
            "tx_errors": None,
            "fcs_errors": None,
            "rx_drops": None,
            "tx_drops": None,
            "link_downs": 4,
            "rx_packets": None,
            "tx_packets": None,
        }
    ]
    assert params["uptime_s"] is None


async def test_a_message_without_names_or_readings_stores_nothing():
    session = AsyncMock()
    await metrics_subscriber._insert_interface_metrics(
        session, {**EVENT, "interfaces": [{"rx_errors": 1}, dict(OLD, name="")]}
    )
    assert health_calls(session) == []


# --- what an alert evaluation reads for one poll message ----------------------


class Memory:
    def __init__(self):
        self.kept, self.expiries = {}, set()

    async def get(self, key):
        return self.kept.get(key)

    async def set(self, key, value, ex=None):
        self.expiries.add(ex)
        self.kept[key] = value

    async def delete(self, key):
        self.kept.pop(key, None)

    async def eval(self, script, keys, key, was, becomes, expiry):
        """The one script used: replace a value only if it is still what the caller read."""
        assert script is link_health._SWAP and keys == 1
        await self.between()
        if (self.kept.get(key) or "") != was:
            return 0
        await self.set(key, becomes, ex=expiry)
        return 1

    async def between(self):
        """Something another worker does after this one read the memory and before it writes."""


class Result(list):
    def mappings(self):
        return self

    def all(self):
        return list(self)


class Store:
    """Stands in for the database: answers the three reads and records which were made."""

    def __init__(self):
        self.samples, self.events, self.medians, self.reads, self.sessions = [], [], [], [], 0
        self.limits = {}

    def __call__(self):
        self.sessions += 1
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def connection(self, execution_options):
        assert execution_options == {"isolation_level": "AUTOCOMMIT"}

    async def execute(self, statement, params):
        assert params["tenant"] == "t1" and params["device"] == "d1"
        for name, rows in (
            ("samples", self.samples),
            ("events", self.events),
            ("medians", self.medians),
        ):
            if statement is getattr(link_health, "_" + name.upper()):
                self.reads.append(name)
                self.limits[name] = params.get("limit")
                return Result(rows)
        raise AssertionError("unexpected statement")


def sample(minutes_ago, name="ether1", **readings):
    row = dict.fromkeys(
        ("uptime_s", "oper_up", "speed_mbps", "link_downs", "rx_errors", "tx_errors",
         "fcs_errors", "rx_drops", "tx_drops", "rx_packets", "tx_packets")
    )  # fmt: skip
    return dict(row, time=at(minutes_ago), interface=name, **readings)


@pytest.fixture
def poll(monkeypatch):
    store, memory = Store(), Memory()
    monkeypatch.setattr(link_health, "AdminAsyncSessionLocal", store)

    async def evaluate(interfaces):
        store.reads.clear()
        store.sessions = 0
        found = await link_health.alert_metrics("t1", "d1", NOW, interfaces, memory)
        assert memory.expiries == {link_health.REMEMBER}
        return found, list(store.reads), store.sessions

    evaluate.store, evaluate.memory = store, memory
    return evaluate


def down(minutes_ago, name="ether1"):
    """A link-down log line as the events read returns it."""
    return (at(minutes_ago), "syslog", name + link_health.LINK_DOWN_LOG, None)


async def test_a_read_that_stays_within_its_caps_cuts_nothing(monkeypatch):
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 4)
    monkeypatch.setattr(link_health, "MAX_EVENTS", 2)
    store = Store()
    store.samples = [sample(m, link_downs=0) for m in range(4)]
    store.events = [down(1), down(2)]
    samples, events, medians, cut = await link_health.read(store, "t1", "d1", NOW)
    assert (len(samples), len(events), medians, cut) == (4, 2, {}, {})
    # Each read asks for one row more than its cap, so a cut is known and not guessed.
    assert store.limits == {"samples": 5, "events": 3}
    # The reads as others use them are unchanged.
    assert await link_health.load(store, "t1", "d1", NOW) == (samples, events, medians)


async def test_a_read_that_passes_a_cap_keeps_the_newest_and_says_from_when(monkeypatch):
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 4)
    monkeypatch.setattr(link_health, "MAX_EVENTS", 2)
    store = Store()
    # One more than the cap, as the statement would return, in no particular order.
    store.samples = [sample(m, link_downs=0) for m in (2, 4, 0, 3, 1)]
    store.events = [down(7), down(1), down(5)]
    samples, events, _, cut = await link_health.read(store, "t1", "d1", NOW)
    # The oldest one read of each kind that was cut.
    assert cut == {"samples": at(3), "events": at(5)}
    # What is returned covers one span, from the later of the two: the link-down five
    # minutes ago was read, and is left out because the samples do not reach back to it.
    assert sorted(x["time"] for x in samples) == [at(3), at(2), at(1), at(0)]
    assert [e["at"] for e in events] == [at(1)]
    # The reads as others use them give everything a cap let through, untrimmed.
    samples, events, _ = await link_health.load(store, "t1", "d1", NOW)
    assert (len(samples), sorted(e["at"] for e in events)) == (4, [at(5), at(1)])


async def test_the_record_of_polls_has_the_same_cap_as_the_stored_rows(monkeypatch):
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 3)
    store = Store()
    # A row from before the window is not part of the cap: there is one per interface at most.
    store.samples = [sample(40, link_downs=0), sample(2, link_downs=1)] + [
        dict(sample(m), poll=True) for m in (4, 3, 2, 1)
    ]
    samples, _, _, cut = await link_health.read(store, "t1", "d1", NOW)
    assert cut == {"samples": at(3)}
    # The row from before the window stands in for the poll three minutes ago, and is
    # itself outside the span returned.
    assert [(x["time"], x["link_downs"]) for x in sorted(samples, key=lambda x: x["time"])] == [
        (at(3), 0),
        (at(2), 1),
        (at(1), 1),
    ]


def test_the_report_says_what_was_cut_and_from_when_it_examined():
    samples = series(link_downs=[0, 1])
    whole = link_health.report(samples, [], NOW)
    assert (whole["cut"], whole["examined_from"]) == ([], NOW - link_health.WINDOW)
    assert whole["window_minutes"] == 15
    part = link_health.report(samples, [], NOW, cut={"samples": at(9), "events": at(4)})
    # The later of the two: from there on everything was examined.
    assert (part["cut"], part["examined_from"]) == (["events", "samples"], at(4))
    assert part["window_minutes"] == 15


async def test_an_evaluation_on_a_cut_read_still_evaluates_and_warns_once(
    poll, monkeypatch, caplog
):
    monkeypatch.setattr(link_health, "MAX_SAMPLES", 4)
    caplog.set_level("WARNING", logger="app.services.link_health")
    poll.store.samples = [sample(m, link_downs=5 - m) for m in range(5)]
    found, reads, _ = await poll([dict(OLD, link_downs=5)])
    # What was found in the part examined is still true.
    assert found["link_flapping"] == 3 and reads == ["samples", "events"]
    poll.store.samples = [sample(m, link_downs=6 - m) for m in range(5)]
    found, _, _ = await poll([dict(OLD, link_downs=6)])
    assert found["link_flapping"] == 3
    warned = [r.getMessage() for r in caplog.records]
    assert len(warned) == 1 and "d1" in warned[0] and "samples" in warned[0], warned
    # Once the read fits again and is cut later, it is said again.
    poll.store.samples = [sample(m, link_downs=7) for m in range(2)]
    await poll([dict(OLD, link_downs=7)])
    poll.store.samples = [sample(m, link_downs=9 - m) for m in range(5)]
    await poll([dict(OLD, link_downs=9)])
    assert len(caplog.records) == 2


async def test_the_first_message_reads_everything_and_a_repeat_reads_nothing(poll):
    message = [dict(OLD, link_downs=4, rx_errors=0, rx_packets=10)]
    poll.store.samples = [
        sample(1, link_downs=4, rx_errors=0),
        sample(0, link_downs=4, rx_errors=0),
    ]
    assert await poll(message) == (
        {"link_flapping": 0, "link_errors_rising": 0},
        ["samples", "events"],
        1,
    )
    # Packets moved, nothing watched did, and nothing was found last time: no session at all.
    assert await poll([dict(OLD, link_downs=4, rx_errors=0, rx_packets=999)]) == ({}, [], 0)
    assert await poll([dict(OLD, link_downs=4, rx_errors=0, rx_packets=999)]) == ({}, [], 0)


async def test_errors_moving_reads_the_samples_only(poll):
    await poll([dict(OLD, link_downs=4, rx_errors=0)])
    poll.store.samples = [
        sample(1, link_downs=4, rx_errors=0),
        sample(0, link_downs=4, rx_errors=1),
    ]
    found, reads, sessions = await poll([dict(OLD, link_downs=4, rx_errors=1)])
    assert (found, reads, sessions) == (
        {"link_flapping": 0, "link_errors_rising": 1},
        ["samples"],
        1,
    )
    # Something was found, so the next unchanged message is still evaluated: it can resolve.
    poll.store.samples = [
        sample(1, link_downs=4, rx_errors=1),
        sample(0, link_downs=4, rx_errors=1),
    ]
    found, reads, _ = await poll([dict(OLD, link_downs=4, rx_errors=1)])
    assert (found, reads) == ({"link_flapping": 0, "link_errors_rising": 0}, ["samples"])
    assert await poll([dict(OLD, link_downs=4, rx_errors=1)]) == ({}, [], 0)


async def test_a_link_down_count_that_rose_reads_the_events_until_it_leaves_the_window(poll):
    await poll([dict(OLD, link_downs=4)])
    poll.store.samples = [sample(1, link_downs=4), sample(0, link_downs=7)]
    found, reads, _ = await poll([dict(OLD, link_downs=7)])
    assert (found, reads) == ({"link_flapping": 3}, ["samples", "events"])
    # Unchanged since, but three link-downs are still inside the window.
    found, reads, _ = await poll([dict(OLD, link_downs=7)])
    assert (found, reads) == ({"link_flapping": 3}, ["samples", "events"])
    poll.store.samples = [sample(1, link_downs=7), sample(0, link_downs=7)]
    found, reads, _ = await poll([dict(OLD, link_downs=7)])
    assert (found, reads) == ({"link_flapping": 0}, ["samples", "events"])
    assert await poll([dict(OLD, link_downs=7)]) == ({}, [], 0)


async def test_a_speed_that_changed_reads_the_median(poll):
    await poll([dict(OLD, link_downs=0, speed_mbps=1000, oper_up=True)])
    assert await poll([dict(OLD, link_downs=0, speed_mbps=1000, oper_up=True)]) == ({}, [], 0)
    poll.store.samples = [
        sample(1, link_downs=0, speed_mbps=1000, oper_up=True),
        sample(0, link_downs=0, speed_mbps=100, oper_up=True),
    ]
    poll.store.medians = [("ether1", 1000)]
    found, reads, _ = await poll([dict(OLD, link_downs=0, speed_mbps=100, oper_up=True)])
    assert (found, reads) == ({"link_flapping": 0, "link_speed_drop": 90.0}, ["samples", "medians"])
    # The drop is still reported, so the median is still read though the speed is steady.
    poll.store.samples = [sample(0, link_downs=0, speed_mbps=100, oper_up=True)]
    found, reads, _ = await poll([dict(OLD, link_downs=0, speed_mbps=100, oper_up=True)])
    assert (found, reads) == ({"link_flapping": 0, "link_speed_drop": 90.0}, ["samples", "medians"])


async def test_a_device_with_no_link_down_counter_is_asked_for_its_events_every_time(poll):
    # Over SNMP, or from an older poller, only a trap or a log line shows a link-down.
    message = [dict(OLD, oper_up=True, rx_errors=0)]
    poll.store.samples = [sample(0, oper_up=True, rx_errors=0)]
    _, reads, _ = await poll(message)
    assert reads == ["samples", "events"]
    assert await poll(message) == ({}, ["events"], 1)
    poll.store.events = [
        (at(3), "syslog", "ether1 link down", None),
        (at(2), "syslog", "ether1 link down", None),
        (at(1), "syslog", "ether1 link down", None),
    ]
    found, reads, _ = await poll(message)
    assert (found, reads) == ({"link_flapping": 3}, ["events", "samples"])
    assert (await poll([]))[1] == ["samples", "events"]


async def test_what_is_remembered_is_kept_per_organization_and_device(poll):
    await poll([dict(OLD, link_downs=4)])
    assert list(poll.memory.kept) == ["link:seen:t1:d1"]
    # A message that is not a list of interfaces is evaluated as one with none.
    assert (await poll(None))[1] == ["samples", "events"]


# --- what the device page is told ---------------------------------------------


def test_the_report_gives_growth_by_the_delta_rule_and_leaves_unknown_out():
    samples = (
        series(link_downs=[0, 1, 2, 3], rx_errors=[5, 5, 5, 5], rx_drops=[0, 2, 4, 6],
               tx_drops=[1, 1, 1, 2], oper_up=[True] * 4)
        + series("ether2", rx_errors=[900, 900, 1, 2], fcs_errors=[None] * 4, speed_mbps=[1000] * 3 + [100])
        + series("ether3", oper_up=[False, False])
        + series("old", start=40, link_downs=[0, 9])
    )  # fmt: skip
    events = [trap(9, interface=None), log(5, 0, "ether9")]
    told = link_health.report(samples, events, NOW, medians={"ether2": 1000})
    assert {k: told[k] for k in ("as_of", "window_minutes", "limits", "unnamed_link_downs")} == {
        "as_of": NOW,
        "window_minutes": 15,
        "limits": {"flapping": 3, "errors_rising": 3, "speed_drop": 10},
        "unnamed_link_downs": 1,
    }
    items = {i["interface"]: i for i in told["items"]}
    # An interface whose samples are all older than the window is absent.
    assert list(items) == ["ether1", "ether2", "ether3", "ether9"]
    assert items["ether1"] == {
        "interface": "ether1", "at": at(11), "oper_up": True, "speed_mbps": None,
        "median_speed_mbps": None, "errors": 0, "fcs_errors": None, "drops": 7, "link_downs": 3,
        "measures": {"flapping": 3, "errors_rising": 0}, "findings": ["flapping"],
    }  # fmt: skip
    # A counter that restarted: the interval is unknown, and the rest is counted.
    assert (items["ether2"]["errors"], items["ether2"]["link_downs"]) == (1, None)
    assert items["ether2"]["measures"] == {"errors_rising": 1, "speed_drop": 90.0}
    assert items["ether2"]["findings"] == ["speed_drop"]
    assert items["ether2"]["median_speed_mbps"] == 1000
    # Nothing could be worked out: no measure, rather than a zero.
    assert (items["ether3"]["measures"], items["ether3"]["errors"]) == ({}, None)
    # Seen only in a log line.
    assert items["ether9"] == {
        "interface": "ether9", "at": None, "oper_up": None, "speed_mbps": None,
        "median_speed_mbps": None, "errors": None, "fcs_errors": None, "drops": None,
        "link_downs": None, "measures": {"flapping": 1}, "findings": [],
    }  # fmt: skip
    assert link_health.report([], [], NOW)["items"] == []


# --- a row is kept only when a watched reading moved ---------------------------


@pytest.fixture
def stored(memory):
    """Polls go through the subscriber. Answers with the health rows each one stored.

    The table is stood in for by the times of the rows stored, which is all the statement
    reads back: it stores the interfaces named, or all of them when the newest row is not
    the one the memory named. A poll that is not committed leaves no rows.
    """
    table, put_back = [], []

    async def poll(minutes_ago, interfaces, commit=True, **event):
        moment, kept_rows = at(minutes_ago), []

        async def execute(statement, params=None):
            result = MagicMock()
            if statement is metrics_subscriber._RESTORE:
                put_back.append((params["names"], params["times"], params["seen"]))
            if statement is metrics_subscriber._INSERT_HEALTH:
                assert (params["tenant_id"], params["device_id"]) == (key["tenant_id"], key["device_id"])  # fmt: skip
                mine = [t for t, owner in table if owner == key]
                rows = json.loads(params["rows"])
                if max(mine, default=None) == params["newest"]:
                    rows = [r for r in rows if r["interface"] in params["moved"]]
                kept_rows.extend(rows)
                result.rowcount = len(rows)
            return result

        message = {**EVENT, "collected_at": moment.isoformat(), "interfaces": interfaces, **event}
        key = {k: message[k] for k in ("tenant_id", "device_id")}
        session = AsyncMock()
        session.execute.side_effect = execute
        await metrics_subscriber._insert_interface_metrics(session, message)
        # Traffic counters are stored on every poll whatever link health does.
        assert any("interface_metrics" in str(c.args[0]) for c in session.execute.await_args_list)
        if commit and kept_rows:
            table.append((moment, key))
        return kept_rows

    poll.memory, poll.table, poll.put_back = memory, table, put_back
    return poll


def names(rows):
    return [r["interface"] for r in rows]


async def test_a_poll_that_repeats_the_last_one_stores_no_link_health_row(stored):
    ports = [
        dict(OLD, oper_up=True, rx_errors=3, link_downs=6, rx_packets=7),
        dict(OLD, name="ether2", oper_up=True, speed_mbps=1000, rx_drops=1, rx_packets=7),
    ]
    assert names(await stored(10, ports)) == ["ether1", "ether2"]
    assert await stored(9, ports) == []
    # Packets move on every poll and are not a reason to keep a row.
    busy = [dict(p, rx_packets=p["rx_packets"] + 5000, tx_packets=9) for p in ports]
    assert await stored(8, busy) == []
    # One interface's errors moved: its row alone, with the packets and uptime as they are now.
    moved = [dict(busy[0], rx_errors=4), busy[1]]
    (row,) = await stored(7, moved, uptime="2h")
    assert (row["interface"], row["rx_errors"], row["rx_packets"], row["tx_packets"]) == (
        "ether1", 4, 5007, 9,
    )  # fmt: skip
    assert await stored(6, moved) == []


@pytest.mark.parametrize(
    "change",
    [
        dict(oper_up=False),
        dict(speed_mbps=100),
        dict(rx_errors=1),
        dict(tx_errors=1),
        dict(fcs_errors=1),
        dict(rx_drops=1),
        dict(tx_drops=1),
        dict(link_downs=1),
        # A reading the device stops stating is a change: it is unknown from here on.
        dict(rx_errors=None),
    ],
)
async def test_each_watched_reading_that_moves_is_kept(stored, change):
    port = dict(OLD, oper_up=True, speed_mbps=1000, rx_errors=0, tx_errors=0, fcs_errors=0,
                rx_drops=0, tx_drops=0, link_downs=0)  # fmt: skip
    await stored(5, [port])
    assert await stored(4, [port]) == []
    assert len(await stored(3, [dict(port, **change)])) == 1


async def test_an_unchanged_interface_is_still_kept_once_an_hour(stored):
    port = [dict(OLD, oper_up=True, link_downs=2)]
    assert len(await stored(120, port)) == 1
    assert await stored(119, port) == [] and await stored(61, port) == []
    # An hour after its last row: readers must be able to find a recent one.
    assert len(await stored(60, port)) == 1
    assert await stored(59, port) == [] and await stored(1, port) == []
    assert len(await stored(0, port)) == 1
    assert link_health.KEEP == 3600


async def test_rows_that_were_remembered_and_never_committed_are_stored_again(stored):
    port = [dict(OLD, oper_up=True), dict(OLD, name="ether2", oper_up=True)]
    await stored(4, port)
    # The transaction of this poll did not commit: its row is remembered and is not there.
    moved = [dict(port[0], oper_up=False), port[1]]
    assert names(await stored(3, moved, commit=False)) == ["ether1"]
    # The table does not end where the memory says, so everything is stored, and again
    # on the poll after, when nothing is remembered. Then it is quiet.
    assert names(await stored(2, moved)) == ["ether1", "ether2"]
    assert names(await stored(1, moved)) == ["ether1", "ether2"]
    assert await stored(0, moved) == []
    # Remembered for longer than a row may stand in for.
    assert stored.memory.expiries == {2 * link_health.KEEP}


async def test_each_device_of_each_organization_is_remembered_apart(stored):
    port = [dict(OLD, oper_up=True)]
    assert len(await stored(3, port)) == 1
    assert len(await stored(2, port, device_id="another-device")) == 1
    assert len(await stored(2, port, tenant_id="another-organization")) == 1
    assert await stored(1, port) == []
    assert len(stored.memory.kept) == 3


@pytest.mark.parametrize("broken", ["unreachable", "garbage", "wrong shape", "flushed"])
async def test_without_a_usable_memory_every_row_is_stored(stored, monkeypatch, broken):
    port = [dict(OLD, oper_up=True), dict(OLD, name="ether2", oper_up=True)]
    await stored(3, port)
    if broken == "unreachable":
        monkeypatch.setattr(alert_evaluator, "_get_redis", AsyncMock(side_effect=OSError("down")))
    elif broken == "flushed":
        stored.memory.kept.clear()
    else:
        for key in stored.memory.kept:
            stored.memory.kept[key] = "{not json" if broken == "garbage" else '["ether1"]'
    # Nothing is lost and the poll is stored: a row too many, never one too few.
    assert len(await stored(2, port)) == 2


async def test_a_reading_that_moved_while_the_memory_was_away_is_not_mistaken_for_the_old_one(
    stored, monkeypatch
):
    up = [dict(OLD, oper_up=True), dict(OLD, name="ether2", oper_up=True)]
    down = [dict(up[0], oper_up=False), up[1]]
    await stored(5, up)
    assert await stored(4, up) == []
    # The memory cannot be reached while the link goes down: everything is stored.
    reach = alert_evaluator._get_redis
    monkeypatch.setattr(alert_evaluator, "_get_redis", AsyncMock(side_effect=OSError("down")))
    assert names(await stored(3, down)) == ["ether1", "ether2"]
    # It is back, and still says "up" was the last thing stored. The link is up again.
    # The table's newest row is not the one it remembers, so "up" is stored and not skipped.
    monkeypatch.setattr(alert_evaluator, "_get_redis", reach)
    assert [(r["interface"], r["oper_up"]) for r in await stored(2, up)] == [
        ("ether1", True),
        ("ether2", True),
    ]
    assert names(await stored(1, up)) == ["ether1", "ether2"]
    assert await stored(0, up) == []


async def test_two_workers_storing_polls_of_one_device_at_once_lose_no_reading(stored):
    up = [dict(OLD, oper_up=True), dict(OLD, name="ether2", oper_up=True)]
    down = [dict(up[0], oper_up=False), up[1]]
    await stored(5, up)
    seen = []

    async def another_worker():
        # Runs once, after this worker read the memory and before it writes to it.
        stored.memory.between = AsyncMock()
        seen.append(await stored(3, up))

    # One worker has the poll where the link went down. Before it has written what it will
    # remember, another stores the next poll, where the link is up again.
    stored.memory.between = another_worker
    first = await stored(4, down)
    # The later poll saw nothing new and stored nothing. The earlier one then finds it is
    # no longer the latest: it stores every reading it has and drops what is remembered.
    assert seen == [[]]
    assert [(r["interface"], r["oper_up"]) for r in first] == [("ether1", False), ("ether2", True)]
    # The later poll read ether1 as the row stored five minutes ago. That row is stored
    # again after the late one, so the later poll does not read as "down".
    assert stored.put_back == [(["ether1"], [at(5)], at(3))]
    # And the next poll stores everything.
    assert [(r["interface"], r["oper_up"]) for r in await stored(2, up)] == [
        ("ether1", True),
        ("ether2", True),
    ]
    assert await stored(1, up) == []


async def test_a_poll_that_arrives_after_a_later_one_is_stored_whole(stored):
    port = [dict(OLD, link_downs=1), dict(OLD, name="ether2", link_downs=0)]
    await stored(5, port)
    assert await stored(2, port) == []
    # Redelivered or late: a poll from before the one just looked at.
    late = [dict(port[0], link_downs=2), port[1]]
    assert names(await stored(3, late)) == ["ether1", "ether2"]
    # The poll already looked at read ether1 as its row of five minutes ago: put back.
    assert stored.put_back == [(["ether1"], [at(5)], at(2))]
    # The next poll is stored whole, whatever it reads, and then it is quiet again.
    assert names(await stored(1, late)) == ["ether1", "ether2"]
    assert await stored(0, late) == []
    # The same message delivered twice stores nothing the second time.
    assert await stored(0, late) == []
    assert len(stored.put_back) == 1


async def test_a_memory_that_never_holds_still_stores_every_row(stored):
    port = [dict(OLD, oper_up=True)]
    await stored(3, port)
    # Another worker replaces what is remembered every time this one has read it.
    stored.memory.eval = AsyncMock(return_value=0)
    assert len(await stored(2, port)) == 1
    # Also for a device with no row yet, where the table has nothing to disagree with.
    assert len(await stored(2, port, device_id="another-device")) == 1
    assert stored.memory.eval.await_count == 6


# --- reading the kept rows back as one sample per poll ------------------------


def polls(name, *minutes_ago):
    return [(at(m), name) for m in minutes_ago]


def test_a_poll_without_a_row_reads_as_the_last_row_kept():
    rows = series(start=4, step=2, link_downs=[5, 6], rx_errors=[1, 1], uptime_s=[1000, 1120])
    samples = link_health.filled(rows, polls("ether1", 4, 3, 2, 1, 0))
    assert sorted((s["time"], s["link_downs"], s["uptime_s"]) for s in samples) == [
        (at(4), 5, 1000),
        (at(3), 5, 1060),  # filled in: the uptime moves on with the clock
        (at(2), 6, 1120),
        (at(1), 6, 1180),
        (at(0), 6, 1240),
    ]
    found = measures(samples, [], NOW)
    # Known and zero for the quiet intervals, which is what lets an alert resolve.
    assert (value(found, "flapping"), value(found, "errors_rising")) == (1, 0)


def test_a_row_from_before_the_window_says_what_the_interface_read_when_it_began():
    before = series(start=50, link_downs=[4], rx_errors=[0])
    rows = before + series(start=1, link_downs=[7], rx_errors=[0])
    found = measures(link_health.filled(rows, polls("ether1", 3, 2, 1, 0)), [], NOW)
    assert value(found, "flapping") == 3
    # A row older than two hours speaks for nothing: the interface was not being polled.
    old = series(start=125, link_downs=[4], rx_errors=[0])
    rows = old + series(start=1, link_downs=[7], rx_errors=[0])
    found = measures(link_health.filled(rows, polls("ether1", 3, 2, 1, 0)), [], NOW)
    assert value(found, "flapping") == 0


def test_an_interface_is_filled_only_for_the_polls_it_was_seen_in():
    rows = series(start=5, link_downs=[1]) + series("vlan9", start=5, link_downs=[1])
    samples = link_health.filled(rows, polls("ether1", 5, 4, 3) + polls("vlan9", 5))
    assert sorted((s["interface"], s["time"]) for s in samples) == [
        ("ether1", at(5)), ("ether1", at(4)), ("ether1", at(3)), ("vlan9", at(5)),
    ]  # fmt: skip
    # A poll of an interface that never had a row gives nothing.
    assert link_health.filled([], polls("ether1", 1, 0)) == []


def test_errors_rising_needs_consecutive_polls_not_consecutive_rows():
    # Errors rose at minutes 6, 3 and 0. Three rows in a row, but never two polls in a row.
    rows = series(start=7, link_downs=[0], rx_errors=[0]) + [
        dict(time=at(m), interface="ether1", link_downs=0, rx_errors=e)
        for m, e in ((6, 1), (3, 2), (0, 3))
    ]
    every_minute = polls("ether1", *range(7, -1, -1))
    assert value(measures(link_health.filled(rows, every_minute), [], NOW), "errors_rising") == 1
    # The same rows from polls that were three minutes apart are a run of three.
    apart = polls("ether1", 6, 3, 0)
    assert value(measures(link_health.filled(rows, apart), [], NOW), "errors_rising") == 3


def test_the_error_ratio_between_two_kept_rows_is_taken_over_the_whole_span():
    def run(packets_before):
        rows = series(start=10, rx_errors=[0], rx_packets=[packets_before]) + series(
            start=2, rx_errors=[1, 2, 3], rx_packets=[1_000_000, 1_000_100, 1_000_200]
        )
        samples = link_health.filled(rows, polls("ether1", *range(10, -1, -1)))
        return value(measures(samples, [], NOW), "errors_rising")

    # One error in the 100 packets since the last kept row counts, as do the next two.
    assert run(999_900) == 3
    # One error in a million packets since the last kept row is below the floor.
    assert run(0) == 2


def test_after_a_quiet_hour_errors_rising_is_found_by_the_fourth_rising_poll_at_the_latest():
    # An hour with nothing stored and a great many packets, then errors on every poll at
    # one in a hundred packets. Stored per poll, the third rising poll would be the finding.
    def found(rising_polls):
        rows = series(start=59, rx_errors=[0], rx_packets=[0]) + [
            dict(time=at(m), interface="ether1", rx_errors=n, rx_packets=10**9 + n * 100)
            for n, m in enumerate(range(rising_polls - 1, -1, -1), 1)
        ]
        samples = link_health.filled(rows, polls("ether1", *range(59, -1, -1)))
        return value(findings(samples, [], NOW), "errors_rising")

    # The first rising poll is judged against every packet since the last stored row and
    # falls below the floor, so the run starts one poll later. It is never later than that.
    assert (found(3), found(4), found(5)) == (None, 3, 4)
    # Flapping is not delayed: every link-down is stored with the poll that saw it.
    rows = series(start=59, link_downs=[0]) + series(start=2, link_downs=[1, 2, 3])
    samples = link_health.filled(rows, polls("ether1", *range(59, -1, -1)))
    assert value(findings(samples, [], NOW), "flapping") == 3


def test_a_restart_between_two_kept_rows_is_seen_from_the_uptime_and_the_clock():
    # Kept ten minutes apart. The counters climbed past their old values and so did the
    # uptime, but the device has been up for less time than passed between the rows.
    rows = [
        dict(time=at(10), interface="ether1", link_downs=1, rx_errors=1, uptime_s=120),
        dict(time=at(0), interface="ether1", link_downs=4, rx_errors=9, uptime_s=300),
    ]
    found = measures(link_health.filled(rows, polls("ether1", *range(10, -1, -1))), [], NOW)
    assert (value(found, "flapping"), value(found, "errors_rising")) == (0, 0)
    # With an uptime that covers the ten minutes the same rows are three link-downs.
    rows[1]["uptime_s"] = 720
    found = measures(link_health.filled(rows, polls("ether1", *range(10, -1, -1))), [], NOW)
    assert value(found, "flapping") == 3
    # A poll that ran a little late is not a restart.
    rows[1]["uptime_s"] = 720 - 59
    found = measures(link_health.filled(rows, polls("ether1", *range(10, -1, -1))), [], NOW)
    assert value(found, "flapping") == 3


def test_kept_rows_read_back_give_the_measures_of_a_row_for_every_poll():
    rng = random.Random(35)
    for _ in range(200):
        every, rows, last, state = [], [], {}, {}
        for name in ("ether1", "ether2"):
            state[name] = dict(
                link_downs=rng.randrange(3), rx_errors=rng.randrange(3), oper_up=True
            )
        for minute in range(30, -1, -1):
            for name, now in state.items():
                if rng.random() < 0.3:
                    key = rng.choice(["link_downs", "rx_errors"])
                    # Now and then a counter starts again, as after a reset.
                    now[key] = 0 if rng.random() < 0.1 else now[key] + rng.randrange(1, 3)
                if rng.random() < 0.1:
                    now["oper_up"] = not now["oper_up"]
                sample = dict(now, time=at(minute), interface=name)
                every.append(sample)
                if last.get(name) != now:
                    rows.append(sample)
                    last[name] = dict(now)
        seen = [(s["time"], s["interface"]) for s in every]
        rng.shuffle(rows)
        rng.shuffle(seen)
        assert measures(link_health.filled(rows, seen), [], NOW) == measures(every, [], NOW)
        told = link_health.report(link_health.filled(rows, seen), [], NOW)
        assert told == link_health.report(every, [], NOW)
