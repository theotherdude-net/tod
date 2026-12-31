"""Bounds and shape of one collector event batch, before any database work."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.services.telemetry_events import MAX_BYTES, MAX_RECORDS, parse

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def batch(n=2, **change):
    tenant, binding = uuid4(), uuid4()
    row = dict(
        tenant_id=str(tenant),
        binding_id=str(binding),
        binding_revision=3,
        site_id=str(uuid4()),
        device_id=str(uuid4()),
        source="syslog",
        source_address="192.0.2.11",
        match="agent",
        received_at=NOW.isoformat(),
        body=dict(message="fixture", severity=5, facility=1, program="system,info"),
    )
    rows = [dict(row, id=str(uuid4())) for _ in range(n)]
    for row in rows:
        for key, value in change.items():
            if key in ("message", "severity", "attributes"):
                row["body"] = dict(row["body"], **{key: value})
            else:
                row[key] = value
    return f"telemetry.events.main.{tenant}.{binding}", rows


def test_valid_batch_keeps_identity_and_time():
    subject, rows = batch()
    got = parse(subject, json.dumps(rows).encode(), NOW)
    assert (got.collector, str(got.tenant), str(got.binding), got.revision) == (
        "main",
        rows[0]["tenant_id"],
        rows[0]["binding_id"],
        3,
    )
    assert [str(r.id) for r in got.records] == [r["id"] for r in rows]
    assert got.records[0].received_at == NOW and got.source == "syslog"


@pytest.mark.parametrize(
    "change",
    [
        dict(tenant_id=str(uuid4())),
        dict(binding_id=str(uuid4())),
        dict(source="flow"),
        dict(match="unknown"),
        dict(source_address="192.0.2.0/24"),
        dict(received_at="2026-12-24T12:00:00"),
        dict(received_at=(NOW + timedelta(minutes=11)).isoformat()),
        dict(received_at=(NOW - timedelta(days=91)).isoformat()),
        dict(message="x" * 2049),
        dict(severity=8),
        dict(attributes={"k": "v" * 8192}),
        dict(binding_revision=0),
    ],
)
def test_one_bad_record_rejects_the_batch(change):
    subject, rows = batch(**change)
    with pytest.raises(ValueError):
        parse(subject, json.dumps(rows).encode(), NOW)


def test_batch_bounds_and_subject():
    subject, rows = batch(MAX_RECORDS + 1)
    with pytest.raises(ValueError):
        parse(subject, json.dumps(rows).encode(), NOW)
    subject, rows = batch()
    data = json.dumps(rows).encode()
    assert parse(subject, data, NOW)
    for bad in (subject.replace(".main.", ".main.x."), "telemetry.events.main", subject + ".x"):
        with pytest.raises(ValueError):
            parse(bad, data, NOW)
    for body in (b"[]", b"{}", b"[1]", b"not json", data + b" " * MAX_BYTES):
        with pytest.raises(ValueError):
            parse(subject, body, NOW)
    # Records of one message share one assignment revision and protocol.
    rows[1]["binding_revision"] = 4
    with pytest.raises(ValueError):
        parse(subject, json.dumps(rows).encode(), NOW)
