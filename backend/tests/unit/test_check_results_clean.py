"""What a place reports is cleaned before the one statement that stores a batch."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.services.check_results import UNSTORABLE, clean

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def result(**more):
    return dict(check_id=str(uuid4()), at=NOW.isoformat(), state="ok", detail={}) | more


@pytest.mark.parametrize(
    "bad",
    [
        dict(latency_ms=float("inf")),
        dict(latency_ms=float("nan")),
        dict(latency_ms=1e39),
        dict(latency_ms="1e999"),
        dict(loss_pct=float("nan")),
        dict(at=(NOW + timedelta(hours=1)).isoformat()),
        dict(at=NOW.replace(tzinfo=None).isoformat()),
    ],
)
def test_a_number_the_database_would_refuse_drops_only_that_result(bad):
    good = result()
    assert [r["check_id"] for r in clean([result(**bad), good], NOW)] == [good["check_id"]]


@pytest.mark.parametrize(
    "detail",
    [
        dict(text="a\x00b"),
        dict(text="\ud800"),
        dict(n=float("inf")),
        dict(values=[1e300] * 20),
        dict(n=10**400),
        {"k\x00": 1},
        dict(a=dict(b=dict(c=dict(d=dict(e=1))))),
        dict(text="x" * 5000),
    ],
)
def test_detail_the_database_would_refuse_is_replaced_and_the_result_is_kept(detail):
    (kept,) = clean([result(state="fail", detail=detail)], NOW)
    assert kept["state"] == "fail" and kept["detail"] == UNSTORABLE
    json.dumps(kept, allow_nan=False).encode()


def test_ordinary_detail_is_kept_as_sent():
    detail = dict(
        expires="2030-01-01", names=["a.example", "b.example"], status=200, ok=True, x=None
    )
    (kept,) = clean([result(detail=detail, latency_ms=12.5, loss_pct=0)], NOW)
    assert kept["detail"] == detail and kept["latency_ms"] == 12.5


@pytest.mark.parametrize("detail", [dict(values=[1e-300] * 20), dict(values=[1e-07] * 480)])
def test_detail_with_numbers_the_database_prints_far_longer_is_replaced(detail):
    # jsonb prints 1e-07 as 0.0000001, so text that fits here would not fit the column.
    (kept,) = clean([result(detail=detail)], NOW)
    assert kept["detail"] == UNSTORABLE


def test_a_reading_too_small_for_its_column_is_stored_as_rounded():
    (kept,) = clean([result(latency_ms=1e-50, loss_pct=1e-50)], NOW)
    assert kept["latency_ms"] == 0 and kept["loss_pct"] == 0
    (kept,) = clean([result(latency_ms=12.3456, loss_pct=None)], NOW)
    assert kept["latency_ms"] == 12.346 and kept["loss_pct"] is None
