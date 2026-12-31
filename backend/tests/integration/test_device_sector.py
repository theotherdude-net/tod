"""A device's sector is on the device's own site, and does not outlast a move."""

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.database import set_tenant_context
from app.models.device import Device
from app.schemas.sector import SectorCreate
from app.schemas.site import SiteCreate
from app.services import sector_service, site_service

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def place(admin_session, app_session, create_test_tenant, create_test_device):
    tenant = await create_test_tenant(admin_session)
    device = await create_test_device(admin_session, tenant.id)
    await admin_session.commit()
    t, d, db = tenant.id, device.id, app_session
    await set_tenant_context(db, str(t))
    tower, office = [
        (await site_service.create_site(db, t, SiteCreate(name=n))).id for n in ("tower", "office")
    ]
    north = (await sector_service.create_sector(db, t, tower, SectorCreate(name="north"))).id

    async def sector():
        return (await db.get(Device, d, populate_existing=True)).sector_id

    return db, t, d, tower, office, north, sector


async def test_a_sector_of_another_site_is_refused(place):
    db, t, d, tower, office, north, sector = place
    for site in (None, office):
        if site:
            await site_service.assign_device_to_site(db, t, site, d)
        with pytest.raises(HTTPException) as refused:
            await sector_service.assign_device_to_sector(db, t, d, north)
        assert refused.value.status_code == 409
    assert await sector() is None


async def test_a_move_ends_the_sector_and_staying_keeps_it(place):
    db, t, d, tower, office, north, sector = place
    one = site_service.assign_device_to_site

    async def many(db, t, site, d):
        await site_service.bulk_assign_devices_to_site(db, t, site, [d])

    for move in (one, many):
        await one(db, t, tower, d)
        await sector_service.assign_device_to_sector(db, t, d, north)
        await move(db, t, tower, d)
        assert await sector() == north
        await move(db, t, office, d)
        assert await sector() is None
    await one(db, t, tower, d)
    await sector_service.assign_device_to_sector(db, t, d, north)
    await site_service.remove_device_from_site(db, t, tower, d)
    assert await sector() is None
