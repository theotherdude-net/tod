from datetime import UTC, datetime
from uuid import uuid4

from app.routers.agents import Probe
from app.services.check_results import UNSTORABLE

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def probe(detail):
    return Probe(check_id=uuid4(), at=NOW, state="fail", detail=detail).detail


def test_a_detail_far_larger_than_any_stored_detail_is_replaced_by_the_note():
    # The fullest detail an agent builds is under 4 KB, and so is one a little over the stored size.
    full = {"server": "2001:db8::53", "answers": ["x" * 200] * 16}
    assert probe(full) == full
    assert probe({"reason": "x" * 4000}) == {"reason": "x" * 4000}
    # Larger than that, the result is still accepted, so one bad result never holds up a delivery.
    for detail in (
        {"reason": "x" * 8192},
        {str(i): i for i in range(2000)},
        {"answers": [["x" * 100] * 100]},
    ):
        assert probe(detail) == UNSTORABLE
