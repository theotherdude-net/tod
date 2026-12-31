import gzip
import json
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.services import agent_events as events

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
LIMIT = 512 * 1024


def request(body, encoding="gzip", length=True, chunk=65536):
    headers = {"content-encoding": encoding} if encoding else {}
    if length:
        headers["content-length"] = str(len(body))

    async def stream():
        for i in range(0, len(body), chunk):
            yield body[i : i + chunk]

    return SimpleNamespace(headers=headers, stream=stream)


def record(address="192.0.2.11", protocol="syslog", at=NOW, data=b"<13>fixture", **extra):
    return dict(
        id=str(uuid4()),
        protocol=protocol,
        address=address,
        at=at.isoformat(),
        data=b64encode(data).decode(),
        **extra,
    )


def test_inflate_bounds_decoded_bytes():
    exact = b"x" * LIMIT
    assert events.inflate(gzip.compress(exact)) == exact
    for bad, status in (
        (gzip.compress(exact + b"x"), 413),
        # 64 MiB of zeros is a few dozen KiB on the wire.
        (gzip.compress(bytes(64 << 20), 1), 413),
        (gzip.compress(b"{}") + gzip.compress(b"{}"), 400),
        (gzip.compress(b"{}") + b"trailing", 400),
        (gzip.compress(b"{}")[:-4], 400),
        (b"{}", 400),
        (b"", 400),
    ):
        with pytest.raises(HTTPException) as refused:
            events.inflate(bad)
        assert refused.value.status_code == status


@pytest.mark.asyncio
async def test_read_bounds_the_wire_before_decoding():
    body = json.dumps({"events": [record()]}).encode()
    parsed = await events.read(request(gzip.compress(body), chunk=7))
    assert len(parsed.events) == 1 and parsed.report is None
    noise = bytes(range(256)) * 2100  # incompressible enough to exceed the wire limit
    for req, status in (
        (request(body, encoding=None), 415),
        (request(body, encoding="identity"), 415),
        (request(noise[: LIMIT + 1]), 413),
        (request(noise[: LIMIT + 1], length=False), 413),
        (request(gzip.compress(b"[]")), 422),
        (request(gzip.compress(json.dumps({"events": [{}] * 501}).encode())), 422),
        (request(gzip.compress(b'{"events":[],"report":{"id":"x"}}')), 422),
    ):
        with pytest.raises(HTTPException) as refused:
            await events.read(req)
        assert refused.value.status_code == status


def test_attribution_comes_from_the_enrollment_only():
    tenant, site, device, agent, other = (uuid4() for _ in range(5))
    a = SimpleNamespace(id=agent, tenant_id=tenant, inventory_site_id=site)
    bound = {
        ("syslog", "192.0.2.11"): SimpleNamespace(
            id=uuid4(), revision=3, device_id=device, site_id=site
        )
    }
    forged = record(tenant_id=str(other), site_id=str(other), device_id=str(other), binding=1)
    rows = [
        forged,
        record(address="192.0.2.12"),
        record(protocol="trap"),
        record(at=NOW + timedelta(seconds=31)),
        record(at=NOW - timedelta(days=7, seconds=1)),
        record(data=b""),
        record(data=b"x" * 8193),
        dict(record(), data="not base64!"),
        dict(record(), id="nope"),
        "text",
        record(data=b"x" * 8192),
    ]
    messages, rejected = events.attribute(a, bound, rows, NOW)
    assert rejected == 9
    assert len(messages) == 1
    subject, data, key = messages[0]
    binding = bound["syslog", "192.0.2.11"]
    assert subject == f"telemetry.raw.main.{tenant}.{binding.id}"
    sent = json.loads(data)
    assert {k: v for k, v in sent.items() if k != "records"} == dict(
        tenant_id=str(tenant),
        site_id=str(site),
        device_id=str(device),
        binding_id=str(binding.id),
        revision=3,
        agent_id=str(agent),
        protocol="syslog",
        address="192.0.2.11",
    )
    assert [r["id"] for r in sent["records"]] == [forged["id"], rows[-1]["id"]]
    assert set(sent["records"][0]) == {"id", "at", "data"}
    assert str(other) not in data.decode()
    # The same records give the same message identity on a retry.
    assert events.attribute(a, bound, rows, NOW)[0][0][2] == key
    assert UUID(sent["records"][0]["id"])


def test_messages_are_bounded_per_binding():
    a = SimpleNamespace(id=uuid4(), tenant_id=uuid4(), inventory_site_id=uuid4())
    bound = {
        ("syslog", "192.0.2.11"): SimpleNamespace(
            id=uuid4(), revision=1, device_id=uuid4(), site_id=a.inventory_site_id
        ),
        ("flow", "192.0.2.11"): SimpleNamespace(
            id=uuid4(), revision=1, device_id=uuid4(), site_id=a.inventory_site_id
        ),
    }
    small = [record() for _ in range(300)]
    large = [record(protocol="flow", data=b"x" * 8192) for _ in range(40)]
    messages, rejected = events.attribute(a, bound, small + large, NOW)
    assert rejected == 0
    sizes = [(json.loads(m[1])["protocol"], len(json.loads(m[1])["records"])) for m in messages]
    assert [n for p, n in sizes if p == "syslog"] == [256, 44]
    assert sum(n for p, n in sizes if p == "flow") == 40
    assert all(len(m[1]) <= 256 * 1024 for m in messages)
    assert len({m[2] for m in messages}) == len(messages)
    assert events.attribute(a, {}, small, NOW) == ([], 300)
