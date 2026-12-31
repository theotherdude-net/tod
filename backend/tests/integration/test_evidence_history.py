"""The evidence history through the real tables: order, window, site grants, audit and scope."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import set_tenant_context
from app.middleware.tenant_context import CurrentUser
from app.routers import events

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

AREAS = {
    "ip/firewall/filter": "firewall",
    "ip/firewall/nat": "firewall",
    "ipv6/firewall": "firewall",
    "ipv6/route": "routing",
    "routing/ospf/instance": "routing",
    "interface/wifi": "wireless",
    "interface/wireless/security-profiles": "wireless",
    "interface/wireguard/peers": "wireguard",
    "interface/bridge": "interface",
    "ip/address": "address",
    "ip/dhcp-server": "dhcp",
    "ip/dns": "dns",
    "system/identity": "other",
}


class Seed:
    """Writes history rows as the superuser and remembers what each should read back as."""

    def __init__(self, db, now):
        self.db, self.now, self.entries = db, now, []

    def ago(self, **delta):
        return self.now - timedelta(**delta)

    def expect(self, id, device, at, kind, facts):
        entry = dict(
            id=id, device_id=device.id, at=at, kind=kind, facts=facts, hostname=device.hostname
        )
        self.entries.append(entry)
        return entry

    async def run(self, sql, **values):
        await self.db.execute(text(sql), values)

    async def alert(self, device, fired, resolved=None, tenant=None, id=None):
        id = id or uuid.uuid4()
        await self.run(
            """INSERT INTO alert_events(id,tenant_id,device_id,status,severity,metric,message,fired_at,resolved_at)
            VALUES(:id,:t,:d,:status,'critical','cpu_load','never returned',:fired,:resolved)""",
            id=id,
            t=tenant or device.tenant_id,
            d=device.id,
            status="resolved" if resolved else "firing",
            fired=fired,
            resolved=resolved,
        )
        if tenant:
            return id
        self.expect(id, device, fired, "alert", {"severity": "critical", "metric": "cpu_load"})
        if resolved:
            self.expect(id, device, resolved, "recovered", {"metric": "cpu_load"})
        return id

    async def note(self, device, alert, at, body, resolution=False, shared=True, tenant=None):
        id = uuid.uuid4()
        await self.run(
            """INSERT INTO incident_notes(id,tenant_id,alert_id,created_at,body,resolution,share_evidence)
            VALUES(:id,:t,:a,:at,:body,:resolution,:shared)""",
            id=id,
            t=tenant or device.tenant_id,
            a=alert,
            at=at,
            body=body,
            resolution=resolution,
            shared=shared,
        )
        if shared and not tenant:
            kind = "team_resolution" if resolution else "team_note"
            self.expect(id, device, at, kind, {"incident_id": str(alert), "report": body})
        return id

    async def diff(self, device, at, components, tenant=None):
        id, owner = uuid.uuid4(), tenant or device.tenant_id
        snapshots = [uuid.uuid4(), uuid.uuid4()]
        for snapshot in snapshots:
            await self.run(
                """INSERT INTO router_config_snapshots(id,tenant_id,device_id,config_text,sha256_hash)
                VALUES(:id,:t,:d,'vault:v1:fixture',:hash)""",
                id=snapshot,
                t=owner,
                d=device.id,
                hash=snapshot.hex * 2,
            )
        await self.run(
            """INSERT INTO router_config_diffs
                (id,tenant_id,device_id,old_snapshot_id,new_snapshot_id,diff_text,lines_added,lines_removed,created_at)
            VALUES(:id,:t,:d,:old,:new,'never returned',3,1,:at)""",
            id=id,
            t=owner,
            d=device.id,
            old=snapshots[0],
            new=snapshots[1],
            at=at,
        )
        for component in components:
            await self.run(
                """INSERT INTO router_config_changes(diff_id,tenant_id,device_id,component,summary,raw_line)
                VALUES(:f,:t,:d,:c,'never returned','never returned')""",
                f=id,
                t=owner,
                d=device.id,
                c=component,
            )
        if not tenant:
            areas = sorted({AREAS[c] for c in components})
            self.expect(id, device, at, "config_change", {"added": 3, "removed": 1, "areas": areas})
        return id

    async def firmware(self, device, created, started=None, completed=None, tenant=None):
        id = uuid.uuid4()
        await self.run(
            """INSERT INTO firmware_upgrade_jobs
                (id,tenant_id,device_id,target_version,architecture,channel,status,created_at,started_at,completed_at)
            VALUES(:id,:t,:d,'7.16.1','arm','stable','completed',:created,:started,:completed)""",
            id=id,
            t=tenant or device.tenant_id,
            d=device.id,
            created=created,
            started=started,
            completed=completed,
        )
        if not tenant:
            at = completed or started or created
            self.expect(id, device, at, "firmware", {"version": "7.16.1", "status": "completed"})
        return id

    async def backup(self, device, at, tenant=None, id=None):
        id = id or uuid.uuid4()
        await self.run(
            """INSERT INTO config_backup_runs(id,tenant_id,device_id,commit_sha,trigger_type,created_at)
            VALUES(:id,:t,:d,'0000000','manual',:at)""",
            id=id,
            t=tenant or device.tenant_id,
            d=device.id,
            at=at,
        )
        if not tenant:
            self.expect(id, device, at, "backup", {})
        return id

    async def audit(self, device, at, action="dependency_changed", upstream=None, tenant=None):
        """Record an upstream assignment. A device, a bare ID or nothing may be named."""
        id = uuid.uuid4()
        named = getattr(upstream, "id", upstream)
        await self.run(
            """INSERT INTO audit_logs(id,tenant_id,action,resource_id,device_id,created_at)
            VALUES(:id,:t,:action,:resource,:d,:at)""",
            id=id,
            t=tenant or device.tenant_id,
            action=action,
            resource=str(named) if named else None,
            d=device.id,
            at=at,
        )
        if tenant or action != "dependency_changed":
            return id
        if upstream is None:
            facts = {"operation": "cleared"}
        elif named is upstream:
            facts = {"operation": "unavailable"}
        else:
            facts = dict(
                operation="assigned", upstream_id=str(upstream.id), upstream=upstream.hostname
            )
        self.expect(id, device, at, "dependency_changed", facts)
        return id


def in_order(entries):
    """Newest first, then by kind, then by ID."""
    return sorted(
        sorted(entries, key=lambda e: (e["kind"], e["id"])), key=lambda e: e["at"], reverse=True
    )


@pytest_asyncio.fixture
async def history(
    admin_session, app_engine, create_test_tenant, create_test_user, create_test_device, monkeypatch
):
    db = admin_session
    now = datetime.now(UTC).replace(microsecond=0)
    seed = Seed(db, now)
    owner, other = await create_test_tenant(db), await create_test_tenant(db)
    person = await create_test_user(db, owner.id)
    stranger = await create_test_user(db, other.id)
    sites = {}
    for name, tenant in [("north", owner), ("south", owner), ("theirs", other)]:
        sites[name] = uuid.uuid4()
        await seed.run(
            "INSERT INTO sites(id,tenant_id,name) VALUES(:id,:t,:name)",
            id=sites[name],
            t=tenant.id,
            name=name,
        )

    async def device(tenant, hostname, address, site=None):
        made = await create_test_device(db, tenant.id, hostname=hostname, ip_address=address)
        made.site_id = sites.get(site)
        await db.flush()
        return made

    core = await device(owner, "core-north", "192.0.2.11", "north")
    edge = await device(owner, "edge-north", "192.0.2.12", "north")
    south = await device(owner, "core-south", "192.0.2.13", "south")
    loose = await device(owner, "bench", "192.0.2.14")
    quiet = await device(owner, "quiet", "192.0.2.15", "north")
    # The other organization uses the same address and hostname.
    theirs = await device(other, "core-north", "192.0.2.11", "theirs")

    first = await seed.alert(core, seed.ago(hours=5), seed.ago(hours=4))
    await seed.alert(core, seed.ago(hours=3))
    await seed.note(core, first, seed.ago(hours=4, minutes=30), "reseated the uplink")
    await seed.note(core, first, seed.ago(hours=3, minutes=50), "replaced the optic", True)
    await seed.note(core, first, seed.ago(hours=3, minutes=40), "private", shared=False)
    await seed.diff(core, seed.ago(hours=6), list(AREAS))
    await seed.diff(edge, seed.ago(hours=6, minutes=30), [])
    await seed.firmware(core, seed.ago(hours=9), seed.ago(hours=8), seed.ago(hours=7))
    await seed.firmware(core, seed.ago(hours=9), seed.ago(hours=8))
    await seed.firmware(core, seed.ago(hours=9))
    await seed.backup(core, seed.ago(hours=10))
    # Equal times: an alert that recovered at once, and two backups, all in one second.
    tie = seed.ago(hours=2)
    await seed.alert(core, tie, tie)
    await seed.backup(core, tie)
    await seed.backup(core, tie)
    await seed.backup(edge, tie)
    await seed.audit(core, seed.ago(hours=11), upstream=edge)
    cross_site = await seed.audit(core, seed.ago(hours=12), upstream=south)
    await seed.audit(core, seed.ago(hours=13))
    await seed.audit(core, seed.ago(hours=14), upstream=uuid.uuid4())
    await seed.audit(core, seed.ago(hours=1), action="device_update", upstream=edge)
    # One minute each side of the 30-day edge.
    edge_of_window = timedelta(days=30)
    kept = await seed.backup(core, now - edge_of_window + timedelta(minutes=1))
    await seed.alert(south, seed.ago(hours=1))
    await seed.backup(loose, seed.ago(minutes=30))
    mine = list(seed.entries)
    dropped = await seed.backup(core, now - edge_of_window - timedelta(minutes=1))
    seed.entries.pop()
    old = await seed.alert(core, seed.ago(days=40), seed.ago(days=31))
    del seed.entries[-2:]

    # The other organization's own history, on its own device.
    theirs_alert = await seed.alert(theirs, seed.ago(hours=5), seed.ago(hours=4))
    await seed.note(theirs, theirs_alert, seed.ago(hours=4), "their repair", True)
    await seed.diff(theirs, seed.ago(hours=6), ["ip/dns"])
    await seed.firmware(theirs, seed.ago(hours=7))
    await seed.backup(theirs, seed.ago(hours=8))
    await seed.audit(theirs, seed.ago(hours=9))
    await db.commit()

    async def no_vault(plaintext, tenant_id):
        return "sealed:" + plaintext

    monkeypatch.setattr("app.services.crypto.encrypt_data_transit", no_vault)

    async def ask(call, *args, user=None, commit=True, superuser=False):
        """Run one request in its own transaction, as the app role unless told otherwise."""
        user = user or CurrentUser(person.id, owner.id, "tenant_admin")
        if superuser:
            result = await call(*args, user, db)
            await db.commit()
            return result
        async with AsyncSession(app_engine, expire_on_commit=False) as session:
            await set_tenant_context(session, str(user.tenant_id))
            try:
                result = await call(*args, user, session)
            except BaseException:
                await session.rollback()
                raise
            await (session.commit() if commit else session.rollback())
            return result

    async def audits():
        rows = await db.execute(
            text("""SELECT tenant_id,user_id,device_id,resource_type,resource_id,details,encrypted_details
                FROM audit_logs WHERE action='evidence_read' ORDER BY created_at""")
        )
        await db.commit()
        return [
            dict(row, encrypted_details=json.loads(row["encrypted_details"].split(":", 1)[1]))
            for row in rows.mappings()
        ]

    def grant(site, tenant=owner, user=person):
        return CurrentUser(
            user.id, tenant.id, "api_key", ["msp:evidence", f"site:{site}"], api_key_id=key
        )

    key = uuid.uuid4()
    return dict(
        seed=seed, ask=ask, audits=audits, grant=grant, key=key, mine=in_order(mine),
        theirs=in_order(seed.entries[len(mine):]), owner=owner, other=other, person=person,
        stranger=stranger, sites=sites, core=core, edge=edge, south=south, loose=loose,
        quiet=quiet, their_device=theirs, first=first, kept=kept, dropped=dropped, old=old,
        cross_site=cross_site,
    )  # fmt: skip


async def test_entries_come_newest_first_then_by_kind_then_by_id(history):
    h = history
    answer = await h["ask"](events.evidence, h["owner"].id, 200, 0, None, None)
    assert answer["tenant_id"] == h["owner"].id and answer["more"] is False
    assert answer["items"] == h["mine"]
    # The fixture really contains ties, so the second and third sort keys are exercised.
    kinds = [e["kind"] for e in answer["items"] if e["at"] == h["seed"].ago(hours=2)]
    assert kinds == ["alert", "backup", "backup", "backup", "recovered"]
    assert {e["kind"] for e in answer["items"]} == {
        "alert", "recovered", "team_note", "team_resolution", "config_change", "firmware",
        "backup", "dependency_changed",
    }  # fmt: skip
    # Raw alert text, diff text and private notes are not part of an entry.
    assert all(set(e) == {"id", "device_id", "at", "kind", "facts", "hostname"} for e in h["mine"])
    assert "never returned" not in str(answer) and "private" not in str(answer)


async def test_pages_walk_the_same_order_without_gaps_or_repeats(history):
    h = history
    total = len(h["mine"])
    walked, offset = [], 0
    while True:
        page = await h["ask"](events.evidence, h["owner"].id, 4, offset, None, None)
        walked += page["items"]
        offset += 4
        assert page["more"] is (offset < total)
        if not page["more"]:
            break
    assert walked == h["mine"]
    exact = await h["ask"](events.evidence, h["owner"].id, total, 0, None, None)
    assert exact["items"] == h["mine"] and exact["more"] is False
    short = await h["ask"](events.evidence, h["owner"].id, total - 1, 0, None, None)
    assert short["items"] == h["mine"][:-1] and short["more"] is True
    assert (await h["ask"](events.evidence, h["owner"].id, 50, total, None, None))["items"] == []


async def test_window_is_thirty_days(history):
    h = history
    ids = [e["id"] for e in (await h["ask"](events.evidence, h["owner"].id, 200, 0, None, None))["items"]]  # fmt: skip
    assert h["kept"] in ids
    assert h["dropped"] not in ids and h["old"] not in ids
    for record, found in [(h["kept"], 1), (h["dropped"], 0), (h["old"], 0)]:
        answer = await h["ask"](events.evidence, h["owner"].id, 50, 0, None, record)
        assert len(answer["items"]) == found


async def test_device_and_record_filters(history):
    h = history
    for device in ("core", "edge", "south", "loose", "quiet"):
        answer = await h["ask"](events.evidence, h["owner"].id, 200, 0, h[device].id, None)
        assert answer["items"] == [e for e in h["mine"] if e["device_id"] == h[device].id]
    assert answer["items"] == []
    answer = await h["ask"](events.evidence, h["owner"].id, 200, 0, None, h["first"])
    assert [(e["kind"], e["id"]) for e in answer["items"]] == [
        ("recovered", h["first"]),
        ("alert", h["first"]),
    ]
    answer = await h["ask"](events.evidence, h["owner"].id, 200, 0, h["edge"].id, h["first"])
    assert answer["items"] == []


async def test_site_grant_sees_its_site_only_and_no_team_notes(history, monkeypatch):
    h = history
    north = h["sites"]["north"]
    in_site = {h["core"].id, h["edge"].id, h["quiet"].id}
    expected = []
    for entry in h["mine"]:
        if entry["device_id"] not in in_site or entry["kind"].startswith("team_"):
            continue
        if entry["id"] == h["cross_site"]:
            # An upstream at another site is not named to this site's grant.
            entry = dict(entry, facts={"operation": "unavailable"})
        expected.append(entry)
    assert len(expected) > 10 and any(e["facts"].get("upstream") == "edge-north" for e in expected)

    async def every(query, result):
        result["matches"] = list(range(len(result["items"])))
        return result

    monkeypatch.setattr(events, "_search", every)
    search = events.EvidenceSearch(term="anything")
    answer = await h["ask"](events.site_search, h["owner"].id, north, search, user=h["grant"](north))  # fmt: skip
    assert answer == dict(
        tenant_id=h["owner"].id, site_id=north, items=expected[:20], more=len(expected) > 20
    )
    # The same window, read without the 20-hit cap that search applies.
    captured = {}

    async def capture(query, result):
        captured.update(result)
        return await every(query, result)

    monkeypatch.setattr(events, "_search", capture)
    await h["ask"](events.site_search, h["owner"].id, north, search, user=h["grant"](north))
    assert captured["items"] == expected and captured["more"] is False
    search = events.EvidenceSearch(term="anything", device_id=h["edge"].id)
    await h["ask"](events.site_search, h["owner"].id, north, search, user=h["grant"](north))
    assert captured["items"] == [e for e in expected if e["device_id"] == h["edge"].id]

    record = await h["ask"](events.site_record, h["owner"].id, north, h["first"], user=h["grant"](north))  # fmt: skip
    assert [(e["kind"], e["id"]) for e in record["items"]] == [
        ("recovered", h["first"]),
        ("alert", h["first"]),
    ]
    assert record["more"] is False and record["tenant_id"] == h["owner"].id

    # The south site's grant reads the south device and nothing from the north.
    south = h["sites"]["south"]
    for site, device, found in [(south, "south", 1), (north, "south", 0), (south, "core", 0)]:
        entry = next(e for e in h["mine"] if e["device_id"] == h[device].id)
        record = await h["ask"](events.site_record, h["owner"].id, site, entry["id"], user=h["grant"](site))  # fmt: skip
        assert len(record["items"]) == found
    # A device with no site belongs to no site grant.
    loose = next(e for e in h["mine"] if e["device_id"] == h["loose"].id)
    for site in (north, south):
        record = await h["ask"](events.site_record, h["owner"].id, site, loose["id"], user=h["grant"](site))  # fmt: skip
        assert record["items"] == []


async def test_site_grant_is_refused_before_any_read(history):
    h = history
    north, foreign = h["sites"]["north"], h["sites"]["theirs"]
    person = CurrentUser(h["person"].id, h["owner"].id, "tenant_admin")
    wide = CurrentUser(h["person"].id, h["owner"].id, "api_key", ["msp:evidence", f"site:{north}", "devices:read"])  # fmt: skip
    cases = [
        (north, person, 403),
        (north, wide, 403),
        (north, h["grant"](h["sites"]["south"]), 403),
        # Another organization's site, and a site that does not exist, read the same.
        (foreign, h["grant"](foreign), 404),
        (missing := uuid.uuid4(), h["grant"](missing), 404),
        # Another organization's key for its own site, aimed at this organization.
        (foreign, h["grant"](foreign, h["other"], h["stranger"]), 403),
    ]
    for site, user, status in cases:
        with pytest.raises(HTTPException) as refused:
            await h["ask"](events.site_record, h["owner"].id, site, h["first"], user=user)
        assert refused.value.status_code == status
    assert await h["audits"]() == []


async def test_every_read_is_audited_with_its_bounds(history):
    h = history
    owner, person, north = h["owner"].id, h["person"].id, h["sites"]["north"]
    await h["ask"](events.evidence, owner, 4, 8, None, None)
    await h["ask"](events.evidence, owner, 200, 0, h["core"].id, None)
    await h["ask"](events.evidence, owner, 50, 0, h["quiet"].id, None)
    await h["ask"](events.site_record, owner, north, h["first"], user=h["grant"](north))
    await h["ask"](events.site_record, owner, north, uuid.uuid4(), user=h["grant"](north))
    # A read whose transaction does not commit leaves no entry.
    await h["ask"](events.evidence, owner, 50, 0, None, None, commit=False)
    core = len([e for e in h["mine"] if e["device_id"] == h["core"].id])

    def entry(details, device=None, key=None):
        return dict(
            tenant_id=owner,
            user_id=person,
            device_id=device,
            resource_type="api_key" if key else None,
            resource_id=str(key) if key else None,
            details={},
            encrypted_details=details,
        )

    site = {"msp_site": str(north)}
    assert await h["audits"]() == [
        entry({"limit": 4, "offset": 8, "count": 4}),
        entry({"limit": 200, "offset": 0, "count": core}, h["core"].id),
        entry({"limit": 50, "offset": 0, "count": 0}),
        entry({"limit": 2, "offset": 0, "count": 2, **site}, key=h["key"]),
        entry({"limit": 2, "offset": 0, "count": 0, **site}, key=h["key"]),
    ]


@pytest.mark.parametrize("superuser", [False, True], ids=["row-policies", "query-alone"])
async def test_two_organizations_never_read_each_other(history, superuser):
    """Once under the row policies, once as a superuser so only the query's own scope applies."""
    h = history
    seed, core, other = h["seed"], h["core"], h["other"].id
    if superuser:
        # Rows filed under the other organization against this organization's device.
        stray = [
            await seed.alert(core, seed.ago(hours=2), seed.ago(hours=1), tenant=other),
            await seed.note(core, h["first"], seed.ago(hours=1), "stray", tenant=other),
            await seed.diff(core, seed.ago(hours=1), ["ip/dns"], tenant=other),
            await seed.firmware(core, seed.ago(hours=1), tenant=other),
            await seed.backup(core, seed.ago(hours=1), tenant=other),
            await seed.audit(core, seed.ago(hours=1), tenant=other),
        ]
        await seed.db.commit()
    ask = h["ask"]
    answer = await ask(events.evidence, h["owner"].id, 200, 0, None, None, superuser=superuser)
    assert answer["items"] == h["mine"]
    stranger = CurrentUser(h["stranger"].id, other, "tenant_admin")
    answer = await ask(events.evidence, other, 200, 0, None, None, user=stranger, superuser=superuser)  # fmt: skip
    if superuser:
        assert not {e["id"] for e in answer["items"]} & set(stray)
        assert all(e["device_id"] == h["their_device"].id for e in answer["items"])
    else:
        assert answer["items"] == h["theirs"]
    assert len(h["theirs"]) == 7 and not {e["id"] for e in h["theirs"]} & {e["id"] for e in h["mine"]}  # fmt: skip

    # Naming the other organization's device or record finds nothing.
    their_record = h["theirs"][0]["id"]
    for device, record in [(h["their_device"].id, None), (None, their_record)]:
        answer = await ask(events.evidence, h["owner"].id, 200, 0, device, record, superuser=superuser)  # fmt: skip
        assert answer["items"] == []
    # Asking for the other organization outright is refused and leaves no audit entry there.
    before = await h["audits"]()
    with pytest.raises(HTTPException) as refused:
        await ask(events.evidence, other, 200, 0, None, None, superuser=superuser)
    assert refused.value.status_code == 403
    assert await h["audits"]() == before
    assert {a["tenant_id"] for a in before} == {h["owner"].id, other}
