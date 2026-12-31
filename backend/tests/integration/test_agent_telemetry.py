"""Agent telemetry needs an explicit, owned inventory site and a pinned target."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

ACTIVE = text("SELECT count(*) FROM telemetry_active_bindings WHERE id=:binding")


async def enroll(db, create_test_tenant, create_test_device, address="192.0.2.11"):
    """One tenant with a sited device, a paired agent and an enabled agent binding."""
    tenant = await create_test_tenant(db)
    row = dict(tenant=tenant.id, address=address, binding=uuid4())
    for name in ("site", "elsewhere"):
        row[name] = await db.scalar(
            text("INSERT INTO sites(tenant_id,name) VALUES(:tenant,:name) RETURNING id"),
            dict(row, name=name),
        )
    device = await create_test_device(db, tenant.id, ip_address=address)
    row["device"] = device.id
    await db.execute(text("UPDATE devices SET site_id=:site WHERE id=:device"), row)
    row["agent"], row["integration"] = (
        await db.execute(
            text("""INSERT INTO remote_agents(tenant_id,label,interval_seconds,targets,digest)
            VALUES(:tenant,'fixture',60,jsonb_build_object(CAST(:device AS text),CAST(:address AS text)),:digest)
            RETURNING id,site_id"""),
            dict(row, device=str(device.id), digest=uuid4().hex * 2),
        )
    ).one()
    await db.execute(
        text("""INSERT INTO telemetry_bindings
            (id,tenant_id,site_id,device_id,collector,path,listener,protocol,address,enabled)
            VALUES(:binding,:tenant,:site,:device,'main','agent',:listener,'syslog',CAST(:address AS inet),true)"""),
        dict(row, listener=str(row["agent"])),
    )
    return row


async def test_agent_binding_needs_owned_site_and_pinned_target(
    admin_session, create_test_tenant, create_test_device
):
    db = admin_session
    row = await enroll(db, create_test_tenant, create_test_device)
    stranger = await enroll(db, create_test_tenant, create_test_device, "192.0.2.12")

    async def active(change=None, **values):
        if change:
            await db.execute(text(change), dict(row, **values))
        return await db.scalar(ACTIVE, row)

    assoc = "UPDATE remote_agents SET inventory_site_id=:value WHERE id=:agent"
    # The enrollment's own identity is not an inventory site and grants nothing.
    assert row["integration"] not in (row["site"], row["elsewhere"])
    assert await active() == 0
    assert await active(assoc, value=row["site"]) == 1

    # Another organization's site can never be associated.
    with pytest.raises(IntegrityError) as denied:
        async with db.begin_nested():
            await active(assoc, value=stranger["site"])
    assert denied.value.orig.sqlstate == "23503"

    for change, restore, values in (
        (assoc, assoc, (row["elsewhere"], row["site"])),
        ("UPDATE devices SET site_id=:value WHERE id=:device",) * 2
        + ((row["elsewhere"], row["site"]),),
        ("UPDATE devices SET ip_address=:value WHERE id=:device",) * 2
        + (("192.0.2.99", row["address"]),),
        (
            "UPDATE remote_agents SET targets=jsonb_build_object(CAST(:device AS text),CAST(:value AS text)) WHERE id=:agent",
        )
        * 2
        + (("192.0.2.99", row["address"]),),
        ("UPDATE remote_agents SET targets=CAST(:value AS jsonb) WHERE id=:agent",) * 2
        + (("{}", '{"%s":"%s"}' % (row["device"], row["address"])),),
        ("UPDATE remote_agents SET digest=:value WHERE id=:agent",) * 2
        + ((None, uuid4().hex * 2),),
    ):
        assert await active(change, value=values[0], device=str(row["device"])) == 0, change
        assert await active(restore, value=values[1], device=str(row["device"])) == 1, restore

    assert await active("UPDATE remote_agents SET revoked_at=now() WHERE id=:agent") == 0
    assert await active("UPDATE remote_agents SET revoked_at=NULL WHERE id=:agent") == 1

    # Removing the site ends the association. The enrollment identity survives.
    await db.execute(text("UPDATE devices SET site_id=NULL WHERE id=:device"), row)
    await db.execute(text("DELETE FROM sites WHERE id=:site"), row)
    kept = (
        await db.execute(
            text("SELECT site_id,inventory_site_id FROM remote_agents WHERE id=:agent"), row
        )
    ).one()
    assert kept == (row["integration"], None)
    assert await db.scalar(ACTIVE, stranger) == 0


async def test_two_enrollments_may_share_an_address(
    admin_session, create_test_tenant, create_test_device
):
    db = admin_session
    rows = [await enroll(db, create_test_tenant, create_test_device) for _ in range(2)]
    for row in rows:
        await db.execute(
            text("UPDATE remote_agents SET inventory_site_id=:site WHERE id=:agent"), row
        )
    found = (
        await db.execute(
            text("""SELECT tenant_id,site_id,device_id,listener,host(address) FROM telemetry_active_bindings
            WHERE id=ANY(CAST(:ids AS uuid[])) ORDER BY id"""),
            dict(ids=[r["binding"] for r in rows]),
        )
    ).all()
    assert sorted(found) == sorted(
        (r["tenant"], r["site"], r["device"], str(r["agent"]), "192.0.2.11") for r in rows
    )


async def test_enrollment_changes_refresh_the_collector(admin_engine):
    names = set()
    async with admin_engine.connect() as db:
        rows = await db.execute(
            text("""SELECT tgname FROM pg_trigger WHERE tgrelid='remote_agents'::regclass
            AND NOT tgisinternal""")
        )
        names = {r.tgname for r in rows}
    assert names == {"notify_enrollment_change"}
