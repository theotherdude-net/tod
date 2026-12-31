"""The API and the poller must agree on the streams either of them may create first."""

import pathlib
import re

from app.services.poller_streams import STREAMS

GO = (pathlib.Path(__file__).parents[3] / "poller/internal/bus/publisher.go").read_text()


def _go(name):
    block = re.search(rf'StreamConfig\{{\s*Name:\s*"{name}"(.*?)\n\t\}}\)', GO, re.S)[1]
    age = re.search(r"MaxAge:\s*([\d* ]+)\* time\.Hour", block)[1]
    size = re.search(r"MaxBytes:\s*([\d* ]+),", block)[1]
    return re.findall(r'"([a-z_.]+\.>)"', block), 3600 * eval(age.strip(" *")), eval(size)


def test_the_streams_are_the_ones_the_poller_makes():
    assert [s.name for s in STREAMS] == ["DEVICE_EVENTS", "WIRELESS_REGISTRATIONS"]
    for ours in STREAMS:
        assert (ours.subjects, ours.max_age, ours.max_bytes) == _go(ours.name)
