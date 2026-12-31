"""A device that has been added but never polled is something to review, not a device reporting."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.services.fleet_workspace import Workspace, workspace


def _device(number, status, last_seen):
    return dict(
        id=UUID(int=number),
        tenant_id=UUID(int=100),
        hostname=f"device-{number}",
        ip_address=f"192.0.2.{number}",
        device_type="routeros",
        unifi_linked=False,
        status=status,
        last_seen=last_seen,
        site_name=None,
        upstream_id=None,
    )


@pytest.mark.parametrize(
    "status, last_seen",
    [
        ("unknown", None),  # saved, nothing has looked at it yet
        ("online", None),  # online only from the handshake made when it was added
        ("offline", None),
    ],
)
def test_a_never_polled_device_needs_review_and_is_never_counted_as_reporting(status, last_seen):
    now = datetime.now(UTC)
    rows = [_device(1, "online", now), _device(2, "online", now), _device(3, status, last_seen)]

    answer = workspace(rows, Workspace(mode="overview"))

    assert answer["total"] == 3
    assert answer["online"] == 2
    assert answer["issues"] == 1
    review = workspace(rows, Workspace(mode="devices", issues=True))
    assert [d["hostname"] for d in review["directory"]["items"]] == ["device-3"]
