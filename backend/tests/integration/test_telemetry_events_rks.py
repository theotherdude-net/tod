"""Stored syslog and trap text as evidence for a model: the RKS row of the telemetry gate.

The companion reads evidence through this route with a scoped key and keeps no copy.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.services import api_key_service
from app.services.telemetry_retention import sweep

from .test_telemetry_events_api import logs  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
S = "Zq7-fixture-Secret9"
VARBINDS = f'[["1.3.6.1.4.1.14988.1.1.99.1","string","community {S}"]]'


@pytest.mark.parametrize("source", ["syslog", "trap"])
async def test_events_rks(logs, admin_engine, source):  # noqa: F811
    s = logs
    tenant = s["owner"]["tenant_id"]
    kept = await s["add"](
        f"radius secret={S} rejected", source=source,
        attributes=f'{{"trap_oid":"1.3.6.1.4.1.14988.1.1.99.0.7","varbinds":{VARBINDS}}}' if source == "trap" else "{}",
    )  # fmt: skip
    old = await s["add"](f"old password={S}", source=source, age=3 * 86400)
    reader = await s["key"]("logs:read")
    window = {
        "from": (s["now"] - timedelta(days=10)).isoformat(),
        "redacted": "true",
        "source": source,
    }

    r = await s["get"](reader, **window)
    body = r.json()
    # Redacted and marked as such.
    assert r.status_code == 200 and body["redacted"] is True and S not in r.text
    assert "[redacted]" in body["items"][0]["message"]
    # Stamped: when TOD answered and when it received each event.
    assert abs(datetime.fromisoformat(body["as_of"]) - datetime.now(UTC)) < timedelta(minutes=1)
    assert [datetime.fromisoformat(i["received_at"]) for i in body["items"]] == [
        s["now"] - timedelta(seconds=60), s["now"] - timedelta(days=3),
    ]  # fmt: skip
    # Linked to its source: the event, its device, how it was attributed and who sent it.
    assert [i["id"] for i in body["items"]] == [kept, old]
    assert {
        (i["device_id"], i["source"], i["match"], i["source_address"]) for i in body["items"]
    } == {(str(s["device"].id), source, "bound", "192.0.2.21")}
    # A key of the other organization reads none of it.
    theirs = await s["key"]("logs:read", who=s["other"])
    assert (await s["get"](theirs, tenant=s["other"]["tenant_id"], **window)).json()["items"] == []
    assert (await s["get"](theirs, **window)).status_code in (403, 404)

    # Deleted rows disappear on the next read.
    await s["db"].execute(
        text(
            "INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes) VALUES(:t,:s,:day,1,100)"
        ),
        dict(t=tenant, s=source, day=(s["now"] - timedelta(days=3)).date()),
    )
    await s["db"].execute(
        text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,:s,1)"),
        dict(t=tenant, s=source),
    )
    await s["db"].commit()
    async with admin_engine.connect() as connection:
        await sweep(connection, datetime.now(UTC))
    assert [i["id"] for i in (await s["get"](reader, **window)).json()["items"]] == [kept]

    # Access is checked again on every read.
    assert await api_key_service.revoke_api_key(s["db"], uuid.UUID(tenant), reader["id"])
    assert (await s["get"](reader, **window)).status_code == 401
