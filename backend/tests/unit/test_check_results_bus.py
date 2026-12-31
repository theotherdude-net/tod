"""A server check result is read from the broker: whose it is comes from the subject."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.services import check_results

TENANT, CHECK = str(uuid4()), str(uuid4())
BODY = dict(
    check_id=CHECK,
    tenant_id=TENANT,
    at="2026-12-24T12:00:00Z",
    state="fail",
    latency_ms=None,
    loss_pct=100.0,
    detail={"reason": "timeout"},
)


def read(subject=None, **changes):
    data = json.dumps(BODY | changes).encode()
    return check_results.parse(subject or f"device.checks.{TENANT}.{CHECK}", data)


def test_a_result_is_read_with_the_organization_from_the_subject():
    tenant, result = read()
    assert str(tenant) == TENANT
    assert result == {k: v for k, v in BODY.items() if k != "tenant_id"}


@pytest.mark.parametrize(
    "subject,changes",
    [
        (f"device.checks.{uuid4()}.{CHECK}", {}),  # another organization's subject
        (f"device.checks.{TENANT}.{uuid4()}", {}),  # another check's subject
        (f"device.checks.{TENANT}", {}),
        (f"device.checks.{TENANT}.{CHECK}.more", {}),
        (f"device.status.{TENANT}.{CHECK}", {}),
        ("device.checks.main.x", {}),
        (None, dict(tenant_id=str(uuid4()))),
        (None, dict(check_id="not-a-uuid")),
    ],
)
def test_a_result_that_disagrees_with_its_subject_is_refused(subject, changes):
    with pytest.raises(ValueError):
        read(subject, **changes)


@pytest.mark.parametrize(
    "data", [b"", b"not json", b"[]", b'"text"', b"{" + b" " * check_results.MAX_BYTES + b"}"]
)
def test_a_body_that_is_not_one_small_object_is_refused(data):
    with pytest.raises(ValueError):
        check_results.parse(f"device.checks.{TENANT}.{CHECK}", data)


def test_the_poller_may_publish_results_and_may_not_read_them():
    config = (Path(__file__).parents[3] / "infrastructure/helm/files/nats.conf").read_text()
    publish, subscribe = config.split("user: poller,")[1].split("subscribe:")
    assert '"device.checks.*.*"' in publish
    assert "device.checks" not in subscribe and '">"' not in subscribe
    # Only the API creates the stream.
    assert "DEVICE_CHECKS" not in publish
