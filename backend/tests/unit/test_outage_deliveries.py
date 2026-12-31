"""What `deliveries` does today, pinned before its grouping input is replaced.

Each case states present behavior, including the parts that look odd. A change here needs a
written reason. The rule that matters most: a channel is told only about devices whose alerts
were already going to it.
"""

import copy
from datetime import UTC, datetime, timedelta

import pytest

from app.services.outage_notifications import deliveries

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
A, B = {"id": "a", "name": "ops"}, {"id": "b", "name": "customer"}


def outage(device, upstream=None, minutes=0):
    return dict(id=device, upstream_id=upstream, offline_at=T0 + timedelta(minutes=minutes))


def event(device, **more):
    return dict(device_id=device, tenant_id="t1", metric="offline", message=f"{device} down") | more


def entry(device, *channels, **more):
    return event(device, **more), list(channels), f"host-{device}"


def summary(device, count, **more):
    text = f"Probable upstream outage · {count} devices offline · See Fleet Health"
    return event(device, **more) | dict(message=text, value=count)


SITE = [outage("root"), outage("c1", "root", 1), outage("c2", "root", 2)]


def test_nothing_queued_sends_nothing():
    assert list(deliveries([], SITE)) == []


def test_without_outage_rows_every_alert_goes_out_once_for_each_channel():
    batch = [entry("root", A, B), entry("c1", A)]
    assert list(deliveries(batch, [])) == [
        (event("root"), [A], "host-root"),
        (event("c1"), [A], "host-c1"),
        (event("root"), [B], "host-root"),
    ]


def test_an_alert_with_no_channel_is_sent_nowhere():
    assert list(deliveries([entry("root")], SITE)) == []


def test_root_and_dependents_become_one_notice_carried_by_the_root():
    batch = [entry("c2", A), entry("root", A, severity="critical"), entry("c1", A)]
    assert list(deliveries(batch, SITE)) == [
        (summary("root", 3, severity="critical"), [A], "host-root")
    ]


def test_the_notice_replaces_two_fields_only_and_leaves_the_queued_event_alone():
    batch = [entry("root", A, value=1.0, threshold=0.0, rule_id="r1"), entry("c1", A)]
    before = copy.deepcopy(batch)
    ((sent, targets, name),) = deliveries(batch, SITE)
    assert batch == before
    assert sent == batch[0][0] | dict(message=sent["message"], value=2)
    assert sent["message"] == "Probable upstream outage · 2 devices offline · See Fleet Health"
    assert (targets, name) == ([A], "host-root")


def test_dependents_of_dependents_are_counted():
    rows = [*SITE, outage("leaf", "c1", 3)]
    batch = [entry(r["id"], A) for r in rows]
    assert list(deliveries(batch, rows)) == [(summary("root", 4), [A], "host-root")]


def test_one_offline_device_is_sent_as_itself():
    assert list(deliveries([entry("root", A)], SITE)) == [(event("root"), [A], "host-root")]


def test_dependent_more_than_five_minutes_from_the_root_is_sent_as_itself():
    rows = [outage("root"), outage("c1", "root", 5), outage("c2", "root", 5.1)]
    batch = [entry(r["id"], A) for r in rows]
    assert list(deliveries(batch, rows)) == [
        (summary("root", 2), [A], "host-root"),
        (event("c2"), [A], "host-c2"),
    ]


def test_dependent_that_went_offline_before_the_root_still_joins_within_five_minutes():
    rows = [outage("root"), outage("c1", "root", -5)]
    batch = [entry(r["id"], A) for r in rows]
    assert list(deliveries(batch, rows)) == [(summary("root", 2), [A], "host-root")]


def test_notices_follow_the_order_of_the_outage_rows_then_the_rest_in_queue_order():
    rows = [*SITE, outage("east"), outage("e1", "east"), outage("lone")]
    batch = [entry(d, A) for d in ("lone", "e1", "c1", "east", "root", "c2")]
    assert list(deliveries(batch, rows)) == [
        (summary("root", 3), [A], "host-root"),
        (summary("east", 2), [A], "host-east"),
        (event("lone"), [A], "host-lone"),
    ]
    assert [sent["device_id"] for sent, _, _ in deliveries(batch, rows[::-1])] == [
        "east",
        "root",
        "lone",
    ]


def test_channels_are_served_in_the_order_first_seen_each_with_its_own_grouping():
    batch = [entry("c1", B, A), entry("root", A), entry("c2", A, B)]
    assert list(deliveries(batch, SITE)) == [
        (event("c1"), [B], "host-c1"),
        (event("c2"), [B], "host-c2"),
        (summary("root", 3), [A], "host-root"),
    ]


def test_a_channel_never_hears_of_a_root_it_was_not_sent():
    """B is sent only the two dependents. It gets them as two alerts and no upstream notice."""
    batch = [entry("root", A), entry("c1", A, B), entry("c2", A, B)]
    sent = list(deliveries(batch, SITE))
    assert sent == [
        (summary("root", 3), [A], "host-root"),
        (event("c1"), [B], "host-c1"),
        (event("c2"), [B], "host-c2"),
    ]
    for notice, targets, name in sent:
        if targets == [B]:
            assert "root" not in (notice["device_id"], name)
            assert "upstream" not in notice["message"]


def test_a_channel_counts_only_the_devices_it_was_sent():
    batch = [entry("root", A, B), entry("c1", A, B), entry("c2", A)]
    assert list(deliveries(batch, SITE)) == [
        (summary("root", 3), [A], "host-root"),
        (summary("root", 2), [B], "host-root"),
    ]


def test_a_missing_middle_device_breaks_the_path_for_that_channel():
    rows = [outage("root"), outage("mid", "root"), outage("leaf", "mid")]
    batch = [entry("root", B), entry("leaf", B)]
    assert list(deliveries(batch, rows)) == [
        (event("root"), [B], "host-root"),
        (event("leaf"), [B], "host-leaf"),
    ]


def test_queued_alert_with_no_outage_row_is_sent_as_itself():
    batch = [entry("root", A), entry("c1", A), entry("other", A, metric="cpu_load")]
    assert list(deliveries(batch, SITE)) == [
        (summary("root", 2), [A], "host-root"),
        (event("other", metric="cpu_load"), [A], "host-other"),
    ]


def test_outage_rows_for_devices_that_were_not_queued_are_ignored():
    assert list(deliveries([entry("c1", A)], SITE)) == [(event("c1"), [A], "host-c1")]


def test_two_queued_alerts_for_one_device_switch_grouping_off_for_that_channel():
    """Present behavior: a repeat for any device sends every alert on that channel singly."""
    batch = [entry("root", A, B), entry("c1", A, B), entry("c1", A, message="again")]
    assert list(deliveries(batch, SITE)) == [
        (event("root"), [A], "host-root"),
        (event("c1"), [A], "host-c1"),
        (event("c1", message="again"), [A], "host-c1"),
        (summary("root", 2), [B], "host-root"),
    ]


def test_the_same_channel_listed_twice_on_one_alert_counts_as_a_repeat():
    batch = [entry("root", A, A), entry("c1", A)]
    assert list(deliveries(batch, SITE)) == [
        (event("root"), [A], "host-root"),
        (event("root"), [A], "host-root"),
        (event("c1"), [A], "host-c1"),
    ]


def test_devices_that_name_each_other_as_upstream_still_end():
    rows = [outage("x", "y"), outage("y", "x")]
    batch = [entry("x", A), entry("y", A)]
    assert list(deliveries(batch, rows)) == [(summary("y", 2), [A], "host-y")]


@pytest.mark.parametrize("size", [2, 40])
def test_the_count_is_the_number_of_devices_in_the_group(size):
    rows = [outage("root")] + [outage(f"c{n}", "root") for n in range(size - 1)]
    batch = [entry(r["id"], A) for r in rows]
    ((sent, _, _),) = deliveries(batch, rows)
    assert sent["value"] == size
    assert f"· {size} devices offline ·" in sent["message"]
