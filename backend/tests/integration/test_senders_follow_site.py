"""A sender's assignment goes where its device goes, and outlives a site."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import set_tenant_context
from app.schemas.site import SiteCreate
from app.services import site_service

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_senders_follow_their_device(
    admin_session, app_engine, create_test_tenant, create_test_device
):
    # A session that commits: what the trigger did is read from outside.
    db, app = admin_session, AsyncSession(app_engine, expire_on_commit=False)
    mine, other = await create_test_tenant(db), await create_test_tenant(db)
    devices = [await create_test_device(db, mine.id, ip_address=f"192.0.2.{n}") for n in (1, 2)]
    theirs = await create_test_device(db, other.id, ip_address="192.0.2.3")
    ids = {"mine": mine.id, "a": devices[0].id, "b": devices[1].id}
    people, stranger = mine.id, theirs.id
    made = {}
    for name, tenant, device, path in (
        ("local", mine.id, ids["a"], "local"),
        ("vpn", mine.id, ids["b"], "vpn"),
        ("agent", mine.id, ids["a"], "agent"),
        ("theirs", other.id, stranger, "local"),
    ):
        made[name] = await db.scalar(
            text("""INSERT INTO telemetry_bindings
                (tenant_id,device_id,collector,path,listener,protocol,address,enabled)
                VALUES(:t,:d,'main',:p,:l,'syslog','192.0.2.1',true) RETURNING id"""),
            dict(t=tenant, d=device, p=path, l=uuid.uuid4().hex),
        )
    await db.commit()

    async def held():
        await db.rollback()
        found = await db.execute(
            text("SELECT id,site_id,revision FROM telemetry_bindings WHERE id=ANY(:ids)"),
            dict(ids=list(made.values())),
        )
        by_id = {r.id: (r.site_id, r.revision) for r in found}
        return {name: by_id.get(key) for name, key in made.items()}

    async def act(call):
        await set_tenant_context(app, str(people))
        done = await call()
        await app.commit()
        return done

    north, south = [
        (
            await act(
                lambda name=name: site_service.create_site(app, people, SiteCreate(name=name))
            )
        ).id
        for name in ("north", "south")
    ]
    start = await held()
    assert start["local"] == (None, 1)

    await act(
        lambda: site_service.bulk_assign_devices_to_site(app, people, north, [ids["a"], ids["b"]])
    )
    # A new revision, so that what the collector still holds under the old one is refused.
    assert await held() == start | {"local": (north, 2), "vpn": (north, 2)}
    # Saying it again changes nothing, and no revision is spent.
    await act(
        lambda: site_service.bulk_assign_devices_to_site(app, people, north, [ids["a"], ids["b"]])
    )
    assert (await held())["local"] == (north, 2)
    await act(lambda: site_service.assign_device_to_site(app, people, south, ids["a"]))
    assert await held() == start | {"local": (south, 3), "vpn": (north, 2)}

    # Without its site the device is still there, and so is its sender.
    await act(lambda: site_service.delete_site(app, people, south))
    after = await held()
    assert after["local"][0] is None and after["vpn"] == (north, 2)
    assert after["agent"] == start["agent"] and after["theirs"] == start["theirs"]
    await app.close()
