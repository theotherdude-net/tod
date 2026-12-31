"""Configuration changes and backups counted per device since a time, for the fleet view."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest_asyncio
from sqlalchemy import text

from app.database import set_tenant_context
from app.routers import operations
from app.services import api_key_service
from app.services import operations as service

from .test_tenant_isolation_audit import _bind_session_factory

SNAPSHOTS = text("""
WITH made AS (
 INSERT INTO router_config_snapshots(tenant_id,device_id,sha256_hash,config_text,collected_at)
 SELECT d.tenant_id,d.id,md5(g::text)||md5(g::text),'fixture',
        CAST(:first AS timestamptz)+g*make_interval(secs => CAST(:step AS double precision))
 FROM devices d, generate_series(0,CAST(:count AS int)) g
 WHERE d.tenant_id=:tenant AND (CAST(:device AS uuid) IS NULL OR d.id=:device)
 RETURNING id,device_id,tenant_id,collected_at),
pairs AS (
 SELECT lag(id) OVER (PARTITION BY device_id ORDER BY collected_at) AS old,id,device_id,tenant_id,
        collected_at FROM made)
INSERT INTO router_config_diffs
 (tenant_id,device_id,old_snapshot_id,new_snapshot_id,diff_text,lines_added,created_at)
SELECT tenant_id,device_id,old,id,'+fixture',1,collected_at FROM pairs WHERE old IS NOT NULL
""")
BACKUPS = text("""
INSERT INTO config_backup_runs(tenant_id,device_id,commit_sha,trigger_type,encryption_tier,created_at)
SELECT d.tenant_id,d.id,'fixture'||g,'scheduled',2,
       CAST(:first AS timestamptz)+g*make_interval(secs => CAST(:step AS double precision))
FROM devices d, generate_series(1,CAST(:count AS int)) g
WHERE d.tenant_id=:tenant AND (CAST(:device AS uuid) IS NULL OR d.id=:device)
""")


@pytest_asyncio.fixture
async def world(client, test_app, admin_session, auth_headers_factory, create_test_device):
    """Two organizations. `changes` makes a chain of snapshots, each differing from the last."""
    test_app.include_router(operations.router, prefix="/api")
    db = admin_session
    since = datetime.now(timezone.utc) - timedelta(hours=12)
    people = {name: await auth_headers_factory(db) for name in ("a", "b")}
    tenant = {name: UUID(person["tenant_id"]) for name, person in people.items()}

    async def device(who, hostname):
        return (await create_test_device(db, tenant[who], hostname=hostname)).id

    async def record(statement, who, device, count, first, step):
        await db.execute(
            statement,
            dict(tenant=tenant[who], device=device, count=count, first=first, step=step),
        )

    async def changes(who, device, count, first, step=60):
        """`count` changes: the newer snapshot of the first is collected one step after `first`."""
        await record(SNAPSHOTS, who, device, count, first, step)

    async def backups(who, device, count, first, step=60):
        """`count` backups, the first one step after `first`."""
        await record(BACKUPS, who, device, count, first, step)

    async def get(who, at=since, org=None, headers=None, **params):
        return await client.get(
            f"/api/tenants/{tenant[org or who]}/operations/activity",
            headers=headers or people[who]["headers"],
            params={"since": at.isoformat(), **params} if at else params,
        )

    return dict(
        db=db,
        since=since,
        people=people,
        tenant=tenant,
        device=device,
        changes=changes,
        backups=backups,
        get=get,
        client=client,
    )


async def test_a_busy_device_is_counted_in_full_where_the_timeline_is_cut(world, app_session):
    w = world
    since, minute = w["since"], timedelta(minutes=1)
    busy = await w["device"]("a", "busy")
    earlier = await w["device"]("a", "earlier")
    await w["device"]("a", "idle")
    theirs = await w["device"]("b", "theirs")
    # Newer snapshots at 90 s and 30 s before the time, then every minute after it: the
    # change that spans the time is counted, the two before it are not.
    start = since - timedelta(seconds=150)
    await w["changes"]("a", busy, 252, start)
    await w["backups"]("a", busy, 33, start)
    await w["changes"]("a", earlier, 4, since - 10 * minute)
    await w["backups"]("a", earlier, 4, since - 10 * minute)
    await w["changes"]("b", theirs, 5, since + minute)
    await w["backups"]("b", theirs, 3, since + minute)
    await w["db"].commit()

    mine = await w["get"]("a")
    assert mine.status_code == 200, mine.text
    assert mine.json()["devices"] == [{"id": str(busy), "changes": 250, "backups": 31}]
    assert datetime.fromisoformat(mine.json()["since"]) == since
    other = await w["get"]("b")
    assert other.json()["devices"] == [{"id": str(theirs), "changes": 5, "backups": 3}]
    assert (await w["get"]("a", org="b")).status_code == 403

    # The same device on the timeline: 285 entries exist and 200 are returned.
    timeline = await w["client"].post(
        f"/api/tenants/{w['tenant']['a']}/operations/timeline",
        headers=w["people"]["a"]["headers"],
        json={"devices": [str(busy)]},
    )
    activities = [entry["activity"] for entry in timeline.json()]
    assert len(activities) == 200
    assert sum(a.startswith("Config changed") for a in activities) < 250

    # Asked for another organization's counts, the application role is given nothing.
    await set_tenant_context(app_session, str(w["tenant"]["a"]))
    crossed = await app_session.execute(
        service.ACTIVITY, {"tenant": w["tenant"]["b"], "since": since, "limit": 10}
    )
    assert crossed.all() == []
    own = await app_session.execute(
        service.ACTIVITY, {"tenant": w["tenant"]["a"], "since": since, "limit": 10}
    )
    assert [tuple(row) for row in own] == [(busy, 250, 31)]


async def test_a_change_collected_exactly_at_the_time_counts_and_a_device_with_none_is_left_out(
    world,
):
    w = world
    since = w["since"]
    edge = await w["device"]("a", "edge")
    only_backups = await w["device"]("a", "only-backups")
    await w["device"]("a", "none")
    theirs = await w["device"]("b", "theirs")
    # Snapshots one minute before the time and exactly at it: one change, collected at the time.
    await w["changes"]("a", edge, 1, since - timedelta(minutes=1))
    await w["backups"]("a", only_backups, 2, since - timedelta(minutes=1))
    await w["changes"]("b", theirs, 2, since - timedelta(days=2), step=3600)
    await w["db"].commit()
    found = {row["id"]: row for row in (await w["get"]("a")).json()["devices"]}
    assert found == {
        str(edge): {"id": str(edge), "changes": 1, "backups": 0},
        str(only_backups): {"id": str(only_backups), "changes": 0, "backups": 2},
    }
    assert (await w["get"]("b")).json()["devices"] == []
    # A later time leaves the same rows out; nothing is counted from before it.
    later = await w["get"]("a", at=since + timedelta(minutes=2))
    assert later.json()["devices"] == []


async def test_the_period_the_number_of_devices_and_the_caller_are_each_limited(
    world, auth_headers_factory, admin_engine, monkeypatch
):
    w = world
    since, db = w["since"], w["db"]
    now = datetime.now(timezone.utc)
    one = await w["device"]("a", "one")
    for device in (one, await w["device"]("a", "two")):
        await w["backups"]("a", device, 1, since)
    await w["backups"]("b", await w["device"]("b", "theirs"), 1, since)
    await db.commit()

    assert len((await w["get"]("a", at=now - timedelta(days=29))).json()["devices"]) == 2
    assert (await w["get"]("a", at=now - timedelta(days=31))).status_code == 422
    assert (await w["get"]("a", at=None)).status_code == 422
    unzoned = (now - timedelta(hours=1)).replace(tzinfo=None).isoformat()
    assert (await w["get"]("a", at=None, since=unzoned)).status_code == 422
    assert (await w["get"]("a", at=None, since="yesterday")).status_code == 422

    with monkeypatch.context() as patch:
        patch.setattr(operations, "ACTIVITY_DEVICES", 1)
        assert (await w["get"]("a")).status_code == 422
        assert len((await w["get"]("b")).json()["devices"]) == 1

    # The fleet view is for an organization's administrators in person.
    for role in ("viewer", "operator"):
        person = await auth_headers_factory(db, role=role, existing_tenant_id=w["tenant"]["a"])
        assert (await w["get"]("a", headers=person["headers"])).status_code == 403
        checked = await w["client"].post(
            f"/api/tenants/{w['tenant']['a']}/operations/{one}/verify", headers=person["headers"]
        )
        assert checked.status_code == 403
    _bind_session_factory(monkeypatch, api_key_service, admin_engine)
    key = await api_key_service.create_api_key(
        db,
        w["tenant"]["a"],
        UUID(w["people"]["a"]["user_id"]),
        "fixture",
        sorted(api_key_service.ALLOWED_SCOPES),
    )
    await db.commit()
    refused = await w["get"]("a", headers={"Authorization": "Bearer " + key["key"]})
    assert refused.status_code == 403, refused.text
    assert (await w["get"]("b", org="a")).status_code == 403


async def test_a_thousand_devices_are_counted_through_indexes(world, app_session, capsys):
    w = world
    since, db = w["since"], w["db"]
    await db.execute(
        text("""INSERT INTO devices(tenant_id,hostname,ip_address,api_port,api_ssl_port,status)
            SELECT :t,'router-'||g,'192.0.2.1',8728,8729,'online' FROM generate_series(1,1000) g"""),
        {"t": w["tenant"]["a"]},
    )
    theirs = await w["device"]("b", "theirs")
    # Twenty snapshots and twenty backups a device, an hour apart, about half after the time.
    first = since - timedelta(hours=10, minutes=30)
    await w["changes"]("a", None, 19, first, step=3600)
    await w["backups"]("a", None, 20, first, step=3600)
    await w["changes"]("b", theirs, 19, first, step=3600)
    await db.commit()
    tables = ("devices", "router_config_snapshots", "router_config_diffs", "config_backup_runs")
    for table in tables:
        await db.execute(text(f"ANALYZE {table}"))
    await db.commit()

    rows = (await w["get"]("a")).json()["devices"]
    assert len(rows) == 1000
    assert {(row["changes"], row["backups"]) for row in rows} == {(9, 10)}
    assert (await w["get"]("b")).json()["devices"] == [
        {"id": str(theirs), "changes": 9, "backups": 0}
    ]

    # A statement that is only explained takes no parameters.
    literal = {
        "tenant": f"'{w['tenant']['a']}'",
        "since": f"'{since.isoformat()}'",
        "limit": "10001",
    }
    statement = service.ACTIVITY.text
    for name, value in literal.items():
        statement = statement.replace(f":{name}", value)
    await set_tenant_context(app_session, str(w["tenant"]["a"]))
    plan = "\n".join(await app_session.scalars(text("EXPLAIN " + statement)))
    with capsys.disabled():
        print(
            "\nCounts for 1,000 devices; 20,020 snapshots, 19,019 changes, 20,000 backups:\n" + plan
        )
    for table in tables[1:]:
        assert f"Seq Scan on {table}" not in plan, plan
    assert "idx_rcd_snapshot_pair" in plan, plan


def test_every_table_the_counts_read_is_limited_to_the_organization():
    statement = " ".join(service.ACTIVITY.text.split())
    tables = ("router_config_snapshots", "router_config_diffs", "config_backup_runs", "devices")
    assert sum(statement.count(table) for table in tables) == statement.count("tenant_id=:tenant")
