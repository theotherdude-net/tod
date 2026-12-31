"""Stored log and trap text through the real API, RLS and API key scopes."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.routers import telemetry
from app.services import api_key_service
from app.services.telemetry_retention import sweep

from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
INSERT = text("""INSERT INTO telemetry_events
    (received_at,id,tenant_id,site_id,device_id,source,match,binding_id,binding_revision,
     device_time_text,severity,facility,program,message,attributes,source_address,collector)
    VALUES(:at,:id,:tenant,:site,:device,:source,:match,gen_random_uuid(),1,
     :time_text,:severity,:facility,:program,:message,CAST(:attributes AS jsonb),'192.0.2.21','main')""")
TENANTS = text("DELETE FROM telemetry_events WHERE tenant_id=ANY(:tenants)")


@pytest_asyncio.fixture
async def logs(
    test_app,
    client,
    admin_session,
    admin_engine,
    auth_headers_factory,
    create_test_device,
    monkeypatch,
):
    test_app.include_router(telemetry.router, prefix="/api")
    test_app.include_router(telemetry.logs, prefix="/api")
    _bind_session_factory(monkeypatch, api_key_service, admin_engine)
    db = admin_session
    owner = await auth_headers_factory(db, role="tenant_admin")
    viewer = await auth_headers_factory(db, role="viewer", existing_tenant_id=owner["tenant_id"])
    other = await auth_headers_factory(db, role="tenant_admin")
    # Both organizations use the same device address.
    device = await create_test_device(db, owner["tenant_id"], ip_address="192.0.2.21")
    second = await create_test_device(db, owner["tenant_id"], ip_address="192.0.2.22")
    theirs = await create_test_device(db, other["tenant_id"], ip_address="192.0.2.21")
    site = await db.scalar(
        text("INSERT INTO sites(tenant_id,name) VALUES(:t,'fixture site') RETURNING id"),
        dict(t=owner["tenant_id"]),
    )
    await db.commit()
    now = datetime.now(UTC).replace(microsecond=0)
    tenants = [uuid.UUID(owner["tenant_id"]), uuid.UUID(other["tenant_id"])]

    async def add(message, age=60, tenant=owner, dev=device, **kw):
        row = dict(
            at=now - timedelta(seconds=age), id=uuid.uuid4(), tenant=tenant["tenant_id"], site=None,
            device=dev.id, source="syslog", match="bound", time_text=None, severity=6, facility=3,
            program="system,info", message=message, attributes="{}",
        ) | kw  # fmt: skip
        await db.execute(INSERT, row)
        await db.commit()
        return str(row["id"])

    async def get(who=owner, tenant=None, **params):
        return await client.get(
            f"/api/tenants/{tenant or owner['tenant_id']}/telemetry/events",
            headers=who["headers"],
            params=params,
        )

    async def messages(who=owner, **params):
        r = await get(who, **params)
        assert r.status_code == 200, r.text
        return [i["message"] for i in r.json()["items"]]

    async def key(*scopes, who=owner):
        made = await api_key_service.create_api_key(
            db, uuid.UUID(who["tenant_id"]), uuid.UUID(who["user_id"]), "fixture", list(scopes)
        )
        return dict(headers={"Authorization": "Bearer " + made["key"]}, id=made["id"])

    yield dict(
        db=db, owner=owner, viewer=viewer, other=other, device=device, second=second, theirs=theirs,
        site=site, now=now, add=add, get=get, messages=messages, key=key,
    )  # fmt: skip
    await db.rollback()
    await db.execute(TENANTS, dict(tenants=tenants))
    for table in ("telemetry_usage", "telemetry_retention", "audit_logs"):
        await db.execute(
            text(f"DELETE FROM {table} WHERE tenant_id=ANY(:tenants)"), dict(tenants=tenants)
        )
    await db.commit()


async def test_events_isolation(logs):
    s = logs
    await s["add"]("ours on the shared address")
    await s["add"]("theirs on the shared address", tenant=s["other"], dev=s["theirs"])
    assert await s["messages"]() == ["ours on the shared address"]
    assert await s["messages"](s["viewer"]) == ["ours on the shared address"]
    assert await s["messages"](s["other"], tenant=s["other"]["tenant_id"]) == [
        "theirs on the shared address"
    ]
    # Another organization's ID is refused, and its device ID finds nothing here.
    assert (await s["get"](s["owner"], tenant=s["other"]["tenant_id"])).status_code == 403
    assert await s["messages"](device_id=str(s["theirs"].id)) == []
    assert (await s["get"](dict(headers={}))).status_code == 401

    # API keys need the logs:read scope. Reading devices is not enough.
    assert (await s["get"](await s["key"]("devices:read"))).status_code == 403
    reader = await s["key"]("logs:read")
    assert await s["messages"](reader) == ["ours on the shared address"]
    assert (await s["get"](reader, tenant=s["other"]["tenant_id"])).status_code == 403


async def test_events_api_revoked_key_fails_on_the_next_page(logs):
    s = logs
    for i in range(3):
        await s["add"](f"line {i}", age=60 + i)
    reader = await s["key"]("logs:read")
    first = (await s["get"](reader, limit=2)).json()
    assert [i["message"] for i in first["items"]] == ["line 0", "line 1"] and first["next"]
    assert await api_key_service.revoke_api_key(
        s["db"], uuid.UUID(s["owner"]["tenant_id"]), reader["id"]
    )
    assert (await s["get"](reader, limit=2, cursor=first["next"])).status_code == 401
    # A session continues from the same cursor.
    assert await s["messages"](limit=2, cursor=first["next"]) == ["line 2"]


async def test_events_api_window_filters_and_paging(logs):
    s = logs
    day = 86400
    await s["add"]("old line", age=day + 3600)
    assert await s["messages"]() == []  # the default window is the last 24 hours
    since = (s["now"] - timedelta(days=2)).isoformat()
    assert await s["messages"](**{"from": since}) == ["old line"]
    until = (s["now"] - timedelta(days=1)).isoformat()
    assert await s["messages"](**{"from": since, "to": until}) == ["old line"]
    for bad in (
        {"from": s["now"].isoformat(), "to": since},  # ends before it starts
        {"from": (s["now"] - timedelta(days=91)).isoformat()},  # longer than any retention
        {"from": "2026-11-18T10:00:00"},  # no zone
        {"limit": 0}, {"limit": 201}, {"severity_max": 8}, {"facility": 24}, {"source": "flow"},
        {"match": "guess"}, {"text": "a"}, {"text": "x" * 81}, {"program": "x" * 129},
        {"cursor": "not-a-cursor"}, {"device_id": "nope"},
    ):  # fmt: skip
        assert (await s["get"](**bad)).status_code == 422, bad

    same = dict(age=30)
    ids = [
        await s["add"]("link down", severity=3, program="interface,info", dev=s["second"], site=s["site"], **same),
        await s["add"]("login failure for user admin", severity=2, facility=4, program="system,error,critical", **same),
        await s["add"]("trap seen", source="trap", match="vpn", severity=None, facility=None, program=None, **same),
        await s["add"]("Disk 100% full_now", severity=4, age=20),
        await s["add"]("disk 1000 fullxnow", severity=4, age=10),
    ]  # fmt: skip
    assert sorted(await s["messages"](severity_max=3)) == [
        "link down",
        "login failure for user admin",
    ]
    assert await s["messages"](facility=4) == ["login failure for user admin"]
    assert await s["messages"](program="interface,info") == ["link down"]
    assert await s["messages"](source="trap") == await s["messages"](match="vpn") == ["trap seen"]
    assert await s["messages"](device_id=str(s["second"].id)) == ["link down"]
    assert await s["messages"](site_id=str(s["site"])) == ["link down"]
    # Text is a literal, case-insensitive substring: % and _ are not wildcards.
    assert await s["messages"](text="DISK 100% FULL_NOW") == ["Disk 100% full_now"]
    assert await s["messages"](text="100%") == ["Disk 100% full_now"]
    assert await s["messages"](text="full_") == ["Disk 100% full_now"]
    assert await s["messages"](text="disk 1") == ["disk 1000 fullxnow", "Disk 100% full_now"]
    assert await s["messages"](text="disk 1", severity_max=4, source="syslog", match="bound") == [
        "disk 1000 fullxnow", "Disk 100% full_now"]  # fmt: skip

    # Newest first. Rows with one receipt time keep a stable order across pages.
    seen, cursor = [], None
    while True:
        page = (await s["get"](limit=2, **({"cursor": cursor} if cursor else {}))).json()
        assert len(page["items"]) <= 2
        seen += [i["id"] for i in page["items"]]
        if not (cursor := page["next"]):
            break
    assert seen[:2] == [ids[4], ids[3]] and sorted(seen) == sorted(ids) and len(set(seen)) == 5

    item = (await s["get"](text="login failure")).json()["items"][0]
    assert item | dict(id=0, received_at=0) == dict(
        id=0, received_at=0, device_id=str(s["device"].id), site_id=None, source="syslog",
        match="bound", device_time=None, device_time_text=None, drift_seconds=None, severity=2,
        facility=4, program="system,error,critical", message="login failure for user admin",
        truncated=False, attributes={}, source_address="192.0.2.21",
    )  # fmt: skip


async def test_events_api_names_trap_variables(logs):
    s = logs
    attributes = """{"version":"2c","trap_oid":"1.3.6.1.6.3.1.1.5.3","varbind_count":3,"varbinds":[
        ["1.3.6.1.2.1.2.2.1.8.7","integer","2"],["1.3.6.1.2.1.31.1.1.1.1.7","string","ether7"],
        ["1.3.6.1.4.1.14988.1.1.99.1","string","x"]]}"""
    await s["add"]("link down", source="trap", attributes=attributes)
    await s["add"]("plain line")
    trap, line = sorted((await s["get"]()).json()["items"], key=lambda i: i["source"], reverse=True)
    # The longest bundled name is given with the rest of the OID. Unknown OIDs get none.
    assert trap["oid_names"] == {
        "1.3.6.1.6.3.1.1.5.3": "linkDown",
        "1.3.6.1.2.1.2.2.1.8.7": "ifOperStatus.7",
        "1.3.6.1.2.1.31.1.1.1.1.7": "ifName.7",
    }
    assert "oid_names" not in line


async def test_events_retention_removes_searchable_text(logs, admin_engine):
    s = logs
    await s["add"]("expired secret phrase", age=3 * 86400)
    await s["add"]("fresh secret phrase", age=60)
    since = (s["now"] - timedelta(days=10)).isoformat()
    search = {"from": since, "text": "secret phrase"}
    assert await s["messages"](**search) == ["fresh secret phrase", "expired secret phrase"]
    await s["db"].execute(
        text("""INSERT INTO telemetry_usage(tenant_id,source,day,rows,bytes)
        VALUES(:t,'syslog',:day,1,100)"""),
        dict(t=s["owner"]["tenant_id"], day=(s["now"] - timedelta(days=3)).date()),
    )
    await s["db"].execute(
        text("INSERT INTO telemetry_retention(tenant_id,source,days) VALUES(:t,'syslog',1)"),
        dict(t=s["owner"]["tenant_id"]),
    )
    await s["db"].commit()
    async with admin_engine.connect() as connection:
        await sweep(connection, datetime.now(UTC))
    assert await s["messages"](**search) == ["fresh secret phrase"]


async def test_events_bounds(logs):
    s = logs
    big = '{"k":"' + "v" * 8000 + '"}'
    for i in range(205):
        await s["db"].execute(
            INSERT,
            dict(
                at=s["now"] - timedelta(seconds=i),
                id=uuid.uuid4(),
                tenant=s["owner"]["tenant_id"],
                site=None,
                device=s["device"].id,
                source="syslog",
                match="bound",
                time_text=None,
                severity=6,
                facility=3,
                program="p",
                message="m" * 2048,
                attributes=big,
            ),  # fmt: skip
        )
    await s["db"].commit()
    r = await s["get"](limit=200)
    page = r.json()
    # The largest rows the table allows, at the largest page: about 10 KiB each.
    assert len(page["items"]) == 200 and page["next"] and len(r.content) < 200 * 11 * 1024
    assert len((await s["get"]()).json()["items"]) == 50


async def test_events_access_is_audited_without_the_search_text(logs):
    s = logs
    await s["add"]("needle in the log")
    audit = text("""SELECT user_id,action,resource_type,details::text,ip_address IS NULL
        FROM audit_logs WHERE tenant_id=:t AND action='telemetry_events_read' ORDER BY created_at""")
    for _ in range(3):
        assert await s["messages"](text="needle") == ["needle in the log"]
    await s["messages"](s["viewer"])
    rows = (await s["db"].execute(audit, dict(t=s["owner"]["tenant_id"]))).all()
    # One row per reader per quarter hour, and nothing about what was searched.
    assert [(str(r[0]), r[1], r[2], r[3]) for r in rows] == [
        (s["owner"]["user_id"], "telemetry_events_read", "telemetry_events", "{}"),
        (s["viewer"]["user_id"], "telemetry_events_read", "telemetry_events", "{}"),
    ]
    assert "needle" not in str(
        (
            await s["db"].execute(
                text("SELECT * FROM audit_logs WHERE tenant_id=:t"), dict(t=s["owner"]["tenant_id"])
            )
        ).all()
    )
    # A refused read is not recorded as access.
    await s["get"](s["owner"], tenant=s["other"]["tenant_id"])
    assert not await s["db"].scalar(
        text(
            "SELECT count(*) FROM audit_logs WHERE tenant_id=:t AND action='telemetry_events_read'"
        ),
        dict(t=s["other"]["tenant_id"]),
    )
