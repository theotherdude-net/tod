from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.device import BulkTagRequest
from app.services.device import assign_tag_to_selection


@pytest.mark.asyncio
@pytest.mark.parametrize("tag_found, count", [(False, 2), (True, 1), (True, 2)])
async def test_bulk_tag_requires_complete_scope(tag_found, count):
    tenant, a, b, tag = (uuid4() for _ in range(4))
    db = AsyncMock()
    db.scalar.side_effect = [tag if tag_found else None, count]
    if tag_found and count == 2:
        await assign_tag_to_selection(db, tenant, [a, b, a], tag)
        sql = db.execute.await_args.args[0]
        assert "ON CONFLICT DO NOTHING" in str(sql)
        assert len(sql.compile().params) == 4
    else:
        with pytest.raises(HTTPException) as err:
            await assign_tag_to_selection(db, tenant, [a, b], tag)
        assert err.value.status_code == 404
        db.execute.assert_not_awaited()
    for call in db.scalar.await_args_list:
        assert tenant in call.args[0].compile().params.values()


@pytest.mark.parametrize("n", [0, 1001])
def test_selection_bounds(n):
    with pytest.raises(ValidationError):
        BulkTagRequest(device_ids=[uuid4()] * n, tag_id=uuid4())
