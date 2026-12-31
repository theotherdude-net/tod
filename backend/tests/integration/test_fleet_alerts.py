"""Alerts across every organization, for a super admin signed in in person.

Each test has two organizations. Requests run under the application login with row-level
security; the fixture writes under the admin login.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.routers import alerts as alert_routes
from app.services import api_key_service, terminal_keys
from app.services.auth import create_access_token, revoke_user_tokens

from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

FLEET = "/api/fleet/alerts"


@pytest_asyncio.fixture
async def fleet(
    client, admin_session, service_engine, auth_headers_factory, create_test_user,
    create_test_device, monkeypatch,
):  # fmt: skip
    db = admin_session
    # A superuser here would pass every grant and policy.
    _bind_session_factory(monkeypatch, api_key_service, service_engine)
    _bind_session_factory(monkeypatch, terminal_keys, service_engine)
    mark = "fleet-" + uuid.uuid4().hex[:10]
    north = await auth_headers_factory(db, role="tenant_admin", tenant_name=mark + "-north")
    south = await auth_headers_factory(db, role="tenant_admin", tenant_name=mark + "-south")
    tenants = [uuid.UUID(north["tenant_id"]), uuid.UUID(south["tenant_id"])]
    root_user = await create_test_user(db, None, role="super_admin")
    await db.commit()
    root = dict(
        headers={
            "Authorization": "Bearer " + create_access_token(root_user.id, None, "super_admin")
        },
        user_id=str(root_user.id),
    )
    began = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
    devices, n = {}, 0

    async def device(who, name):
        made = await create_test_device(db, uuid.UUID(who["tenant_id"]), hostname=name)
        devices[name] = made
        return made

    async def fire(who, dev, severity="warning", status="firing", **more):
        """One alert, a minute after the one before, so every order is exact."""
        nonlocal n
        n += 1
        row = dict(
            id=uuid.uuid4(), t=uuid.UUID(who["tenant_id"]), d=dev.id, status=status,
            severity=severity, metric=more.get("metric", "cpu_load"),
            message=f"{mark} {more.get('message', 'alert')} {n}",
            at=began + timedelta(minutes=n), resolved=more.get("resolved"),
            ack=more.get("acknowledged"), rule=more.get("rule"),
        )  # fmt: skip
        await db.execute(
            text("""INSERT INTO alert_events(id,tenant_id,device_id,rule_id,status,severity,metric,
                    message,fired_at,resolved_at,acknowledged_at)
                VALUES(:id,:t,:d,:rule,:status,:severity,:metric,:message,:at,:resolved,:ack)"""),
            row,
        )
        return str(row["id"])

    async def get(who=root, **params):
        params.setdefault("q", mark)
        return await client.get(
            FLEET, headers=who["headers"], params={k: v for k, v in params.items() if v is not None}
        )

    async def items(who=root, **params):
        r = await get(who, **params)
        assert r.status_code == 200, r.text
        return r.json()["items"]

    async def theirs(who, **params):
        """The organization's own list, as its admin reads it."""
        params.setdefault("q", mark)
        r = await client.get(
            f"/api/tenants/{who['tenant_id']}/alerts", headers=who["headers"], params=params
        )
        assert r.status_code == 200, r.text
        return r.json()

    yield dict(
        db=db, mark=mark, north=north, south=south, root=root, root_user=root_user, began=began,
        device=device, fire=fire, get=get, items=items, theirs=theirs, devices=devices,
    )  # fmt: skip
    await db.rollback()
    for table in ("alert_events", "alert_rules", "maintenance_windows", "terminal_keys"):
        await db.execute(text(f"DELETE FROM {table} WHERE tenant_id=ANY(:t)"), dict(t=tenants))
    await db.commit()


async def _both(s):
    """Three alerts in each organization, interleaved in time, with every filter represented."""
    a1, a2 = await s["device"](s["north"], "alpha-1"), await s["device"](s["north"], "delta-4")
    b1, b2 = await s["device"](s["south"], "bravo-2"), await s["device"](s["south"], "Charlie-3")
    rule = uuid.uuid4()
    await s["db"].execute(
        text("""INSERT INTO alert_rules(id,tenant_id,name,metric,operator,threshold,severity)
            VALUES(:id,:t,'Fixture rule','cpu_load','gt',90,'critical')"""),
        dict(id=rule, t=uuid.UUID(s["south"]["tenant_id"])),
    )
    made = [
        await s["fire"](s["north"], a1, "warning"),
        await s["fire"](s["south"], b1, "critical", rule=rule),
        await s["fire"](s["north"], a2, "critical", acknowledged=s["began"] + timedelta(hours=1)),
        await s["fire"](s["south"], b2, "info", metric="memory_used"),
        await s["fire"](
            s["north"], a1, "info", status="resolved", resolved=s["began"] + timedelta(hours=1)
        ),
        await s["fire"](s["south"], b1, "warning"),
    ]
    await s["db"].commit()
    return made, rule


def _without_org(rows):
    return [{k: v for k, v in row.items() if k != "tenant_name"} for row in rows]


async def test_only_a_super_admin_in_person_may_read_it(fleet, client):
    s = fleet
    await _both(s)
    db = s["db"]
    # Every role inside an organization is refused, with nothing returned.
    for role in ("tenant_admin", "operator", "viewer"):
        who = s["north"]
        if role != "tenant_admin":
            who = dict(
                headers={
                    "Authorization": "Bearer "
                    + create_access_token(
                        uuid.UUID(s["north"]["user_id"]), uuid.UUID(s["north"]["tenant_id"]), role
                    )
                }
            )
        r = await s["get"](who)
        assert (r.status_code, "items" in r.json()) == (403, False), (role, r.text)
        r = await s["get"](who, tenant_id=s["north"]["tenant_id"])
        assert r.status_code == 403, (role, r.text)
    assert (await s["get"](dict(headers={}))).status_code == 401

    # An API key is not a person, whatever it may read and whoever made it.
    for owner, tenant in (
        (s["north"], s["north"]["tenant_id"]),
        (s["root"], s["south"]["tenant_id"]),
    ):
        made = await api_key_service.create_api_key(
            db, uuid.UUID(tenant), uuid.UUID(owner["user_id"]), "fixture",
            ["alerts:read", "alerts:write", "devices:read"],
        )  # fmt: skip
        key = dict(headers={"Authorization": "Bearer " + made["key"]})
        r = await s["get"](key)
        assert (r.status_code, "items" in r.json()) == (403, False), r.text
        # The same key does read its own organization's list.
        own = await client.get(f"/api/tenants/{tenant}/alerts", headers=key["headers"])
        assert own.status_code == 200, own.text

    # Nor is a terminal key, even one that belongs to the super admin.
    token = terminal_keys.PREFIX + uuid.uuid4().hex
    await db.execute(
        text("""INSERT INTO terminal_keys (id, tenant_id, user_id, name, fingerprint, token_hash)
            VALUES (:id, :t, :u, 'fixture', :fp, :digest)"""),
        dict(
            id=uuid.uuid4(),
            t=uuid.UUID(s["north"]["tenant_id"]),
            u=s["root_user"].id,
            fp="SHA256:" + uuid.uuid4().hex,
            digest=api_key_service.hash_key(token),
        ),  # fmt: skip
    )
    await db.commit()
    terminal = dict(headers={"Authorization": "Bearer " + token})
    own = await client.get(
        f"/api/tenants/{s['north']['tenant_id']}/alerts", headers=terminal["headers"]
    )
    assert own.status_code == 200, own.text
    r = await s["get"](terminal)
    assert r.status_code in (401, 403) and "items" not in r.json(), r.text

    # The super admin in person reads both organizations.
    assert len(await s["items"]()) == 6


async def test_a_stale_role_is_refused(fleet):
    s = fleet
    await _both(s)
    assert len(await s["items"]()) == 6
    # The stored role changes; the session still says super admin until it expires.
    await s["db"].execute(
        text("UPDATE users SET role='tenant_admin', tenant_id=:t WHERE id=:id"),
        dict(t=uuid.UUID(s["north"]["tenant_id"]), id=s["root_user"].id),
    )
    await s["db"].commit()
    r = await s["get"]()
    assert (r.status_code, "items" in r.json()) == (403, False), r.text
    # Restored, it reads again; switched off, it does not.
    await s["db"].execute(
        text("UPDATE users SET role='super_admin', tenant_id=NULL, is_active=false WHERE id=:id"),
        dict(id=s["root_user"].id),
    )
    await s["db"].commit()
    assert (await s["get"]()).status_code == 403
    await s["db"].execute(
        text("UPDATE users SET is_active=true WHERE id=:id"), dict(id=s["root_user"].id)
    )
    await s["db"].commit()
    assert len(await s["items"]()) == 6
    # A session revoked on a role change through the product is refused before that.
    from app.services.auth import get_redis

    await revoke_user_tokens(await get_redis(), s["root"]["user_id"])
    assert (await s["get"]()).status_code == 401


async def test_every_row_names_its_organization_and_matches_that_organizations_own_list(fleet):
    s = fleet
    made, rule = await _both(s)
    north, south = s["north"]["tenant_id"], s["south"]["tenant_id"]
    rows = await s["items"]()
    # Newest first across both, each row with its organization.
    assert [r["id"] for r in rows] == made[::-1]
    assert [r["tenant_id"] for r in rows] == [south, north, south, north, south, north]
    assert {r["tenant_id"]: r["tenant_name"] for r in rows} == {
        north: s["mark"] + "-north",
        south: s["mark"] + "-south",
    }
    full = (await s["get"]()).json()
    assert (full["total"], full["page"], full["per_page"]) == (6, 1, 50)

    # Narrowed to one organization it is that organization's own list, field for field.
    b1 = str(s["devices"]["bravo-2"].id)
    filters = [
        {},
        {"status": "firing"},
        {"status": "resolved"},
        {"severity": "critical"},
        {"acknowledged": "true"},
        {"acknowledged": "false"},
        {"device_id": b1},
        {"rule_id": str(rule)},
        {"q": s["mark"] + " alert 4"},
        {"start_date": (s["began"] + timedelta(minutes=3)).isoformat()},
        {"end_date": (s["began"] + timedelta(minutes=3)).isoformat()},
        {"order": "oldest"},
        {"order": "severity"},
        {"order": "device"},
        {"order": "upstream"},
        {"per_page": 2, "page": 2},
    ]
    for f in filters:
        seen = 0
        for who in (s["north"], s["south"]):
            own = await s["theirs"](who, **f)
            got = (await s["get"](tenant_id=who["tenant_id"], **f)).json()
            assert _without_org(got["items"]) == own["items"], f
            assert got["total"] == own["total"], f
            seen += own["total"]
        # Across both, the same filter finds the sum, and only rows of these two.
        both = (await s["get"](**f)).json()
        assert both["total"] == seen, f
        assert {r["tenant_id"] for r in both["items"]} <= {north, south}, f

    # A status another organization's maintenance decides is read in that organization's scope.
    await s["db"].execute(
        text("""INSERT INTO maintenance_windows(tenant_id,name,device_ids,start_at,end_at)
            VALUES(:t,'fixture',CAST(:d AS jsonb),now() - interval '1 hour',now() + interval '1 hour')"""),
        dict(t=uuid.UUID(south), d=json.dumps([b1])),
    )
    await s["db"].commit()
    held = await s["items"](status="maintenance")
    assert [r["id"] for r in held] == [made[5], made[1]]
    assert _without_org(held) == (await s["theirs"](s["south"], status="maintenance"))["items"]
    assert [r["id"] for r in await s["items"](status="firing")] == [made[3], made[2], made[0]]

    # An organization that does not exist is said to be missing, not empty.
    assert (await s["get"](tenant_id=str(uuid.uuid4()))).status_code == 404


async def test_orders_and_pages_run_across_organizations(fleet):
    s = fleet
    made, _ = await _both(s)
    ids = {m: i for i, m in enumerate(made)}

    async def order(name):
        return [ids[r["id"]] for r in await s["items"](order=name)]

    assert await order("newest") == [5, 4, 3, 2, 1, 0]
    assert await order("oldest") == [0, 1, 2, 3, 4, 5]
    # Critical, then warning, then the rest; newest first inside each.
    assert await order("severity") == [2, 1, 5, 0, 4, 3]
    # By device name without regard to case, whichever organization owns it.
    assert await order("device") == [4, 0, 5, 1, 3, 2]
    assert await order("upstream") == [4, 0, 5, 1, 3, 2]

    # Pages join into the whole list with nothing repeated or dropped.
    for name in ("newest", "severity", "device"):
        whole = await s["items"](order=name)
        paged = []
        for page in (1, 2, 3, 4):
            r = (await s["get"](order=name, per_page=2, page=page)).json()
            assert (r["total"], r["page"], r["per_page"]) == (6, page, 2)
            paged += r["items"]
        assert paged == whole, name


async def test_names_differing_only_by_case_page_as_the_database_orders_them(fleet):
    s = fleet
    north, south = s["north"], s["south"]
    tenants = [uuid.UUID(north["tenant_id"]), uuid.UUID(south["tenant_id"])]
    made = {}
    for who, name in (
        (north, "alpha"), (south, "Alpha"), (north, "ALPHA"), (south, "alpha"),
        (north, "Zulu"), (south, "zulu"), (south, "bravo"), (north, "Bravo"),
        (north, "Éclair"), (south, "éclair"),
    ):  # fmt: skip
        made[who["tenant_id"], name] = dev = await s["device"](who, name)
        await s["fire"](who, dev)
    # A second alert on one device, so time decides inside one name.
    await s["fire"](south, made[south["tenant_id"], "alpha"])
    # Each organization's "alpha" hangs under its "zulu", for the upstream order.
    for who, child, parent in ((north, "alpha", "Zulu"), (south, "alpha", "zulu")):
        await s["db"].execute(
            text("UPDATE devices SET upstream_id=:p WHERE id=:c"),
            dict(p=made[who["tenant_id"], parent].id, c=made[who["tenant_id"], child].id),
        )
    await s["db"].commit()

    async def stored(by):
        """The order one query over both organizations gives, read under the admin login."""
        rows = await s["db"].execute(
            text(f"""SELECT ae.id FROM alert_events ae JOIN devices d ON d.id=ae.device_id
                LEFT JOIN devices p ON p.id=d.upstream_id
                WHERE ae.tenant_id=ANY(:t) ORDER BY {by}, ae.fired_at DESC, ae.id"""),
            dict(t=tenants),
        )
        return [str(r[0]) for r in rows]

    async def paged(order):
        rows = []
        for page in (1, 2, 3, 4):
            rows += (await s["get"](order=order, per_page=3, page=page)).json()["items"]
        return rows

    device = 'lower(d.hostname) COLLATE "C", d.hostname COLLATE "C"'
    parent = "COALESCE(p.hostname, d.hostname)"
    by_device = await paged("device")
    assert [r["id"] for r in by_device] == await stored(device)
    names = [r["device_hostname"] for r in by_device]
    # Case does not separate names; it only orders those that are otherwise the same,
    # capitals first, and the first page ends inside that run. The newer alert leads its device.
    assert names[:9] == [
        "ALPHA",
        "Alpha",
        "alpha",
        "alpha",
        "alpha",
        "Bravo",
        "bravo",
        "Zulu",
        "zulu",
    ]
    assert [r["tenant_id"] for r in by_device[2:5]] == [
        south["tenant_id"], south["tenant_id"], north["tenant_id"],
    ]  # fmt: skip
    # Letters outside ASCII are lower-cased by the database alone, so the pages follow it
    # whatever its locale; both spellings come after every ASCII name.
    assert sorted(names[9:]) == ["Éclair", "éclair"]

    by_upstream = await paged("upstream")
    assert [r["id"] for r in by_upstream] == await stored(
        f'lower({parent}) COLLATE "C", {parent} COLLATE "C", {device}'
    )
    assert [r["upstream_name"] or r["device_hostname"] for r in by_upstream][-7:-2] == [
        "Zulu", "Zulu", "zulu", "zulu", "zulu",
    ]  # fmt: skip
    # No sort column leaves the server.
    assert not [k for r in by_device + by_upstream for k in r if k.startswith("sort_")]


async def test_a_read_past_the_bound_is_refused_not_cut_short(fleet, monkeypatch):
    s = fleet
    await _both(s)
    # The deepest row one request may reach, in every organization, is the 1,000th.
    assert alert_routes.FLEET_ALERT_ROWS == 1000
    assert (await s["get"](per_page=200, page=5)).status_code == 200
    for params in (dict(per_page=200, page=6), dict(per_page=1, page=1001)):
        r = await s["get"](**params)
        assert (r.status_code, "items" in r.json()) == (422, False), r.text
        assert "1000" in r.json()["detail"]
    # The same depth is still refused inside one organization: the route has one rule.
    assert (
        await s["get"](per_page=200, page=6, tenant_id=s["north"]["tenant_id"])
    ).status_code == 422

    # More organizations than one request reads: refused, and one organization still answers.
    assert alert_routes.FLEET_ALERT_ORGANIZATIONS == 200
    monkeypatch.setattr(alert_routes, "FLEET_ALERT_ORGANIZATIONS", 1)
    r = await s["get"]()
    assert (r.status_code, "items" in r.json()) == (422, False), r.text
    assert "organization" in r.json()["detail"].lower()
    assert len(await s["items"](tenant_id=s["south"]["tenant_id"])) == 3


async def test_a_timeout_fails_the_whole_request(fleet, admin_engine, monkeypatch):
    s = fleet
    await _both(s)
    assert alert_routes.FLEET_ALERT_SECONDS == 10
    monkeypatch.setattr(alert_routes, "FLEET_ALERT_SECONDS", 1)
    # Another transaction holds the table, so the read of the first organization cannot finish.
    async with admin_engine.connect() as holder:
        await holder.execute(text("LOCK TABLE alert_events IN ACCESS EXCLUSIVE MODE"))
        began = datetime.now(UTC)
        r = await s["get"]()
        took = (datetime.now(UTC) - began).total_seconds()
        await holder.rollback()
    assert (r.status_code, "items" in r.json()) == (504, False), r.text
    assert took < 5, took
    # Released, the next request reads everything again.
    assert len(await s["items"]()) == 6
