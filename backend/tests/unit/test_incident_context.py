from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from app.middleware.tenant_context import CurrentUser
from app.routers import events


@pytest.mark.asyncio
async def test_scope_preserved_when_rks_fails():
    tenant, alert, device = uuid4(), uuid4(), uuid4()
    user = CurrentUser(uuid4(), tenant, "operator")
    db = AsyncMock()
    response = Mock()
    response.mappings.return_value.first.return_value = dict(
        id=alert, device_id=device, kind="offline", affected=3, fired_at="2026-01-01T00:00:00Z"
    )
    db.execute.return_value = response
    with (
        patch("app.services.incident_context.library", return_value={"items": []}),
        patch("app.services.rks_evidence.matches", side_effect=OSError()),
        patch("app.routers.events.log_action"),
    ):
        data = await events.incident_context(tenant, alert, user, db)
        assert data["library_unavailable"] and data["affected"] == 3
        assert "resolutions" not in data
        with pytest.raises(HTTPException) as exc:
            await events.search_resolutions(tenant, events.EvidenceSearch(term="alert"), user, db)
        assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_tenant_denial_before_resolution_access():
    db = AsyncMock()
    user = CurrentUser(uuid4(), uuid4(), "operator")
    with pytest.raises(HTTPException) as exc:
        await events.search_resolutions(uuid4(), events.EvidenceSearch(term="fix"), user, db)
    assert exc.value.status_code == 403
    db.execute.assert_not_called()
