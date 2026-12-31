"""The collector's trap output must be storable as written."""

import json
from pathlib import Path

from app.services.telemetry_events import Body

FIXTURE = Path(__file__).parents[3] / "poller/internal/collect/testdata/trap-events.json"


def test_collector_trap_fixtures_fit_the_event_body():
    events = json.loads(FIXTURE.read_text())
    assert len(events) == 3
    for event in events.values():
        body = Body.model_validate(event)
        assert body.attributes["trap_oid"] and body.attributes["varbinds"]
