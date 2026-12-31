"""Which incident an alert joins. The rule is pure: the same inputs give the same answer."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.services.incidents import assign

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
ROUTER, SWITCH = UUID(int=1), UUID(int=2)


def alert(device=ROUTER, metric="offline", minutes=0.0):
    return dict(
        id=UUID(int=99), device_id=device, metric=metric, fired_at=T0 + timedelta(minutes=minutes)
    )


def incident(n, state, *alerts, opened=-60.0, quiet_since=0.0):
    return dict(
        id=UUID(int=n),
        state=state,
        opened_at=T0 + timedelta(minutes=opened),
        last_activity_at=T0 + timedelta(minutes=quiet_since),
        alerts=set(alerts),
    )


def test_the_first_alert_on_a_device_starts_an_incident():
    assert assign(alert(), [], None) == (None, "trigger", "first")
    elsewhere = incident(1, "open", (SWITCH, "offline"))
    assert assign(alert(), [elsewhere], None) == (None, "trigger", "first")


def test_another_alert_on_a_device_with_an_open_incident_joins_it():
    current = incident(1, "open", (ROUTER, "offline"))
    assert assign(alert(metric="cpu_load"), [current], None) == (
        UUID(int=1),
        "related",
        "same_device",
    )


def test_the_same_alert_firing_again_inside_the_quiet_period_reopens_its_incident():
    quiet = incident(1, "recovered", (ROUTER, "offline"))
    assert assign(alert(minutes=14.99), [quiet], None) == (UUID(int=1), "related", "recurred")
    # Fifteen minutes is no longer "less than fifteen minutes ago".
    assert assign(alert(minutes=15), [quiet], None) == (None, "trigger", "first")


def test_a_recovered_incident_takes_back_only_the_alert_it_already_had():
    quiet = incident(1, "recovered", (ROUTER, "offline"))
    assert assign(alert(metric="cpu_load", minutes=1), [quiet], None) == (None, "trigger", "first")
    assert assign(alert(device=SWITCH, minutes=1), [quiet], None) == (None, "trigger", "first")


def test_a_recurrence_is_preferred_to_another_open_incident_on_the_device():
    quiet = incident(1, "recovered", (ROUTER, "offline"), opened=-30)
    current = incident(2, "open", (ROUTER, "cpu_load"), opened=-90)
    for order in ([quiet, current], [current, quiet]):
        assert assign(alert(minutes=5), order, None)[::2] == (UUID(int=1), "recurred")


def test_equal_candidates_are_chosen_the_same_way_in_any_order():
    older = incident(2, "open", (ROUTER, "cpu_load"), opened=-90)
    newer = incident(1, "open", (ROUTER, "memory"), opened=-30)
    twin = incident(3, "open", (ROUTER, "disk"), opened=-90)
    for order in ([older, newer, twin], [twin, newer, older], [newer, twin, older]):
        assert assign(alert(), order, None)[0] == UUID(int=2)


def test_an_alert_with_no_metric_is_matched_like_any_other():
    quiet = incident(1, "recovered", (ROUTER, None))
    assert assign(alert(metric=None, minutes=1), [quiet], None)[0] == UUID(int=1)


# Gateway 10 leads to switch 11, which leads to access points 12 and 13. Gateway 20 is another site.
UP = {UUID(int=c): UUID(int=p) for c, p in ((11, 10), (12, 11), (13, 11), (21, 20))}


def outage(device, minutes=0.0, **gone):
    """An open incident in which these devices stopped answering, by the minute they did."""
    gone = {UUID(int=int(k[1:])): T0 + timedelta(minutes=v) for k, v in gone.items()}
    found = incident(1, "open", *((d, "offline") for d in gone))
    return assign(alert(UUID(int=device), minutes=minutes), [found | dict(offline=gone)], UP)


def test_a_device_behind_one_that_went_offline_joins_it():
    assert outage(11, 3, d10=0) == (UUID(int=1), "symptom", "upstream_offline")
    assert outage(12, 3, d10=0) == (UUID(int=1), "symptom", "upstream_offline")
    # Noticed in the other order, it is still one event.
    assert outage(10, 3, d12=0) == (UUID(int=1), "related", "downstream_offline")
    # Long after, it is another event.
    assert outage(11, 10.1, d10=0) == (None, "trigger", "first")


def test_devices_behind_the_same_one_that_go_together_are_one_event():
    assert outage(13, 1.9, d12=0) == (UUID(int=1), "symptom", "same_upstream")
    assert outage(13, 2.1, d12=0) == (None, "trigger", "first")


def test_going_offline_at_the_same_time_is_not_enough():
    assert outage(21, 0, d12=0) == (None, "trigger", "first")
    # Neither has an upstream set, so nothing says they belong together.
    assert outage(30, 0, d31=0) == (None, "trigger", "first")


def test_only_offline_alerts_are_joined_across_devices():
    found = incident(1, "open", (UUID(int=10), "cpu_load")) | dict(offline={})
    assert assign(alert(UUID(int=11)), [found], UP)[0] is None
    gone = incident(1, "open", (UUID(int=10), "offline")) | dict(offline={UUID(int=10): T0})
    assert assign(alert(UUID(int=11), metric="cpu_load"), [gone], UP)[0] is None


def test_a_recovered_incident_takes_no_other_device_and_a_loop_ends():
    over = incident(1, "recovered", (UUID(int=10), "offline")) | dict(offline={UUID(int=10): T0})
    assert assign(alert(UUID(int=11)), [over], UP)[0] is None
    round_ = {UUID(int=1): UUID(int=2), UUID(int=2): UUID(int=1)}
    gone = incident(1, "open", (UUID(int=5), "offline")) | dict(offline={UUID(int=5): T0})
    assert assign(alert(UUID(int=1)), [gone], round_)[0] is None
