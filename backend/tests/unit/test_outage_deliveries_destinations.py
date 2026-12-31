"""One more thing `deliveries` does today, pinned beside the others before its input changes."""

from app.services.outage_notifications import deliveries

from .test_outage_deliveries import SITE, entry, event, summary


def test_two_channels_of_one_kind_and_name_are_two_destinations():
    # Only the id tells them apart. Each gets what was sent to it and nothing else.
    first = {"id": "a", "name": "ops", "channel_type": "webhook"}
    second = {"id": "b", "name": "ops", "channel_type": "webhook"}
    batch = [entry("root", first, second), entry("c1", first), entry("c2", first)]
    assert list(deliveries(batch, SITE)) == [
        (summary("root", 3), [first], "host-root"),
        (event("root"), [second], "host-root"),
    ]
