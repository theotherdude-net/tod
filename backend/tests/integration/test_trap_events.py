"""Stored traps from one address in two organizations: who reads them and how long they stay."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.services import api_key_service
from app.services.telemetry_retention import sweep

from .test_telemetry_events_api import logs  # noqa: F401
from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
TRAP = dict(source="trap", severity=None, facility=None, program=None)
LINK_DOWN = '{"version":"2c","trap_oid":"1.3.6.1.6.3.1.1.5.3","varbind_count":0,"varbinds":[]}'


async def test_traps_isolation(logs, service_engine, monkeypatch):  # noqa: F811
    s = logs
    _bind_session_factory(monkeypatch, api_key_service, service_engine)
    theirs = dict(tenant=s["other"], dev=s["theirs"])
    # The fixture stores every row as sent from 192.0.2.21, the address of both devices.
    mine = await s["add"]("ours: link down", attributes=LINK_DOWN, **TRAP)
    await s["add"]("theirs: link down", attributes=LINK_DOWN, **TRAP, **theirs)
    await s["add"]("ours: a log line")
    there = s["other"]["tenant_id"]

    for who in (s["owner"], s["viewer"], await s["key"]("logs:read")):
        assert await s["messages"](who, source="trap") == ["ours: link down"]
        assert await s["messages"](who, text="link down") == ["ours: link down"]
        assert (await s["get"](who, tenant=there, source="trap")).status_code == 403
    for who in (s["other"], await s["key"]("logs:read", who=s["other"])):
        assert await s["messages"](who, tenant=there, source="trap") == ["theirs: link down"]
        assert await s["messages"](who, tenant=there, text="link down") == ["theirs: link down"]
        assert (await s["get"](who, source="trap")).status_code == 403
    # The other organization's device, and the address they share, find nothing of theirs here.
    assert await s["messages"](source="trap", device_id=str(s["theirs"].id)) == []
    item = (await s["get"](source="trap")).json()["items"]
    assert [(i["id"], i["device_id"], i["source_address"]) for i in item] == [
        (mine, str(s["device"].id), "192.0.2.21")
    ]
    # A key that reads devices does not read traps.
    assert (await s["get"](await s["key"]("devices:read"), source="trap")).status_code == 403


async def test_traps_retention(logs, service_engine):  # noqa: F811
    s = logs
    theirs = dict(tenant=s["other"], dev=s["theirs"])
    old, day = 3 * 86400, (s["now"] - timedelta(days=3)).date()
    await s["add"]("ours: old trap phrase", age=old, **TRAP)
    await s["add"]("ours: fresh trap phrase", **TRAP)
    await s["add"]("ours: old log with the trap phrase", age=old - 60)
    await s["add"]("theirs: old trap phrase", age=old, **TRAP, **theirs)
    for who, source in ((s["owner"], "trap"), (s["owner"], "syslog"), (s["other"], "trap")):
        await s["db"].execute(
            text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
                VALUES(:t,:source,:day,1,100)"""),
            dict(t=who["tenant_id"], source=source, day=day),
        )
    # One organization keeps traps for a day. Its logs and its neighbour keep the default.
    await s["db"].execute(
        text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,'trap',1)"),
        dict(t=s["owner"]["tenant_id"]),
    )
    await s["db"].commit()
    search = {"from": (s["now"] - timedelta(days=10)).isoformat(), "text": "trap phrase"}
    there = s["other"]["tenant_id"]
    assert await s["messages"](**search) == [
        "ours: fresh trap phrase",
        "ours: old log with the trap phrase",
        "ours: old trap phrase",
    ]

    async with service_engine.connect() as connection:
        removed = await sweep(connection, datetime.now(UTC))
    assert [(str(d.tenant_id), d.source, d.rows, d.reason) for d in removed] == [
        (s["owner"]["tenant_id"], "trap", 1, "expired")
    ]
    # The expired trap text no longer matches. The log line of the same age still does.
    assert await s["messages"](**search) == [
        "ours: fresh trap phrase",
        "ours: old log with the trap phrase",
    ]
    assert await s["messages"](source="trap", **search) == ["ours: fresh trap phrase"]
    assert await s["messages"](s["other"], tenant=there, **search) == ["theirs: old trap phrase"]
