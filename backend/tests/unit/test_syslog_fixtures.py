"""The collector's syslog output must be storable as written."""

from pathlib import Path

from app.services.telemetry_events import Body

FIXTURES = Path(__file__).parents[3] / "poller/internal/collect/testdata/syslog"


def test_collector_syslog_fixtures_fit_the_event_body():
    files = sorted(FIXTURES.glob("*.json"))
    assert len(files) == 5
    for file in files:
        body = Body.model_validate_json(file.read_text())
        assert body.message
        if body.device_time:
            assert body.drift_seconds == -11
