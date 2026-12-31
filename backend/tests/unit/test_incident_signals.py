"""What an incident's alerts say about it, as rows the signature is built from. Pure."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.services.incidents import signals
from app.services.signatures import signature

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
AGENT, DEVICE, CHECK = (str(UUID(int=n)) for n in (7, 8, 9))


def alert(metric, minutes=0.0, check_kind=None):
    return dict(metric=metric, fired_at=T0 + timedelta(minutes=minutes), check_kind=check_kind)


def tokens(*alerts):
    return signature(dict(signals=signals(alerts)))


def test_each_kind_of_alert_becomes_its_signal_in_the_order_they_fired():
    assert tokens(
        alert("link_flapping", 3),
        alert("offline", 5),
        alert("link_errors_rising", 1),
        alert(f"check:{CHECK}", 6, "http"),
        alert(f"agent:{AGENT}:snmp:{DEVICE}", 7),
        alert(f"agent:{AGENT}:offline", 8),
    ) == [
        "errors_rising",
        "flapping",
        "device_offline",
        "check_failed:http",
        "remote_snmp",
        "vantage_lost",
    ]


def test_a_check_whose_kind_is_not_known_is_still_a_failed_check():
    # The check was deleted, or it is an agent's own check, which has no stored kind.
    assert tokens(alert(f"check:{CHECK}"), alert(f"agent:{AGENT}:check:gateway")) == [
        "check_failed:other"
    ]


def test_alerts_that_say_nothing_about_the_event_add_nothing():
    quiet = ("cpu_load", "memory_used_pct", "client_count", "link_speed_drop", "", None,
             "offline ", "agent:x:offline", f"agent:{AGENT}:snmp:", f"check:{CHECK}:extra")  # fmt: skip
    assert signals([alert(m) for m in quiet]) == []
    assert signals([]) == []


def test_no_name_or_id_from_a_metric_reaches_a_row():
    rows = signals([alert(f"agent:{AGENT}:check:gateway"), alert(f"agent:{AGENT}:snmp:{DEVICE}")])
    for row in rows:
        assert set(row) <= {"kind", "at", "check_kind"}
        assert all(AGENT not in str(v) and "gateway" not in str(v) for v in row.values())


def test_the_same_alerts_in_any_order_give_the_same_rows():
    some = [alert("offline", 2), alert("link_flapping", 1), alert("offline", 9)]
    assert signature(dict(signals=signals(some))) == signature(dict(signals=signals(some[::-1])))
    assert tokens(*some) == ["flapping", "device_offline"]
