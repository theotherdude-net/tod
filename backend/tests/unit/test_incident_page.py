"""An incident in one sentence, and a flood of log lines as a few. Both are pure."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.services.incident_page import collapse, headline

GATE, SWITCH, AP, FAR = (UUID(int=n) for n in range(1, 5))
NAMES = {GATE: "gate", SWITCH: "switch", AP: "ap", FAR: "far"}
UP = {SWITCH: GATE, AP: GATE}


@pytest.mark.parametrize(
    ("alerts", "said"),
    [
        ([(GATE, "offline")], "gate went offline"),
        ([(SWITCH, "offline"), (GATE, "offline")], "gate went offline, with 1 device behind it"),
        ([(SWITCH, "offline"), (AP, "offline")], "2 devices behind gate went offline"),
        # Nothing records that these two belong together, so nothing is claimed.
        ([(AP, "offline"), (FAR, "offline")], "2 devices went offline"),
        ([(GATE, "cpu_load")], "gate: processor load is high"),
        ([(GATE, "cpu_load"), (GATE, "offline")], "gate went offline"),
        (
            [(GATE, "link_flapping"), (AP, "cpu_load")],
            "gate: a link keeps dropping, and 1 more device",
        ),
        ([(GATE, "check:" + str(AP))], "gate: a service check failed"),
        ([(GATE, "agent:x:offline")], "gate: a remote poller stopped reporting"),
        ([(GATE, "something_new")], "gate: an alert fired"),
        ([(UUID(int=99), "offline")], "A removed device went offline"),
        ([], "No alert is recorded for this incident"),
    ],
)
def test_headline(alerts, said):
    assert headline(alerts, NAMES, UP) == said


def test_a_loop_of_upstreams_ends():
    alerts = [(GATE, "offline"), (SWITCH, "offline")]
    assert headline(alerts, NAMES, {GATE: SWITCH, SWITCH: GATE}) == "2 devices went offline"


@pytest.mark.parametrize(
    ("up", "title", "clue"),
    [
        (
            {SWITCH: AP, AP: GATE},
            "gate went offline, with 1 device behind it",
            "Check gate and its uplink first.",
        ),
        ({SWITCH: AP, AP: GATE, GATE: GATE}, "2 devices went offline", None),
        ({SWITCH: AP, AP: GATE, GATE: FAR, FAR: AP}, "2 devices went offline", None),
    ],
)
def test_shared_path_with_repeated_alerts_and_a_possible_loop(up, title, clue):
    from app.services.incident_page import overview_clue

    alerts = [(SWITCH, "offline"), (AP, "cpu_load"), (SWITCH, "offline"), (GATE, "offline")]
    assert headline(alerts, NAMES, up) == title
    assert overview_clue(alerts, NAMES, up, None) == clue


def line(seconds, message, device=GATE, **more):
    at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
    return SimpleNamespace(
        id=UUID(int=int(seconds) + 100), received_at=at, device_id=device, message=message,
        **(dict(source="syslog", program="interface", severity=3) | more),
    )  # fmt: skip


def test_a_run_of_one_message_is_one_entry_with_a_count():
    rows = [line(s, f"ether{s} link down") for s in (0, 30, 80)]
    (one,) = collapse(rows, NAMES)
    assert one["title"] == "interface: ether0 link down (3 times)"
    assert (one["at"], one["severity"], one["at_source"]) == (
        rows[0].received_at,
        "warning",
        "received",
    )


def test_a_pause_another_device_or_another_message_starts_a_new_entry():
    rows = [line(0, "down"), line(61, "down"), line(62, "down", AP), line(63, "up")]
    assert len(collapse(rows, NAMES)) == 4


def test_overview_clue_requires_a_recorded_path_or_a_processor_reading():
    from app.services.incident_page import overview_clue

    alerts = [(GATE, "offline"), (SWITCH, "offline")]
    assert overview_clue(alerts, NAMES, {}, None) is None
    assert overview_clue(alerts, NAMES, UP, None) == "Check gate and its uplink first."
    assert overview_clue(alerts, NAMES, {GATE: SWITCH, SWITCH: GATE}, None) is None
    assert overview_clue([(GATE, "cpu_load")], NAMES, UP, None) is None
    assert overview_clue([(GATE, "cpu_load")], NAMES, UP, 96) == "Processor load reached 96%."
