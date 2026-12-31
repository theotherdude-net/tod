from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import agents


@pytest.mark.asyncio
async def test_inventory_site_is_explicit_and_owned():
    tenant, site = uuid4(), uuid4()
    # An older client that omits the field leaves the association alone.
    assert "site" not in agents.Tasks().model_fields_set
    assert agents.Tasks(site=None).model_fields_set == {"site"}
    db = AsyncMock()
    assert await agents.inventory_site(db, tenant, None) is None
    db.scalar.assert_not_awaited()
    db.scalar.return_value = site
    assert await agents.inventory_site(db, tenant, site) == site
    assert db.scalar.await_args.args[1] == dict(t=tenant, site=site)
    db.scalar.return_value = None
    with pytest.raises(HTTPException) as denied:
        await agents.inventory_site(db, tenant, site)
    assert denied.value.status_code == 422
