"""Keep ordered SSE consumers flowing under sustained JetStream traffic."""

from pathlib import Path
import re

from app.services.sse_manager import _SUBSCRIPTIONS


def test_api_can_reply_to_flow_control_only_for_live_streams():
    config = (Path(__file__).parents[3] / "infrastructure/helm/files/nats.conf").read_text()
    api, poller = config.split("user: poller,")
    publish = api.split("user: api,")[1].split("subscribe:")[0]
    assert set(re.findall(r'"(\$JS\.FC\.[^"]+)"', publish)) == {
        f"$JS.FC.{stream}.*.*" for stream, _, _ in _SUBSCRIPTIONS
    }
    assert "$JS.FC." not in poller
