from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.middleware.tenant_context import CurrentUser
from app.routers import api_keys, events


async def test_grant_requires_exclusive_scope_local_site_and_expiration(monkeypatch):
    t, s = uuid4(), uuid4()
    user = CurrentUser(uuid4(), t, "tenant_admin")
    db = AsyncMock()
    create = AsyncMock()
    monkeypatch.setattr(api_keys, "create_api_key", create)
    future = datetime.now(UTC) + timedelta(hours=1)
    for site, scopes, expiry in [
        (s, ["devices:read"], future),
        (s, ["msp:evidence", "devices:read"], future),
        (None, ["msp:evidence"], future),
        (s, ["msp:evidence"], None),
        (s, ["msp:evidence"], future - timedelta(days=1)),
        (s, ["msp:evidence"], future.replace(tzinfo=None)),
        (s, ["msp:evidence"], future),
    ]:
        db.scalar.return_value = None
        body = api_keys.ApiKeyCreate(
            name="support", msp_site_id=site, scopes=scopes, expires_at=expiry
        )
        with pytest.raises(HTTPException) as exc:
            await api_keys.create_key(t, body, Request({"type": "http"}), db, user)
        assert exc.value.status_code in (404, 422)
    db.scalar.assert_awaited_once()
    create.assert_not_awaited()


async def test_grant_rechecked_before_indexing(monkeypatch):
    t, s = uuid4(), uuid4()
    db = AsyncMock()
    search = AsyncMock()
    monkeypatch.setattr(events, "_search", search)
    grant = ["msp:evidence", f"site:{s}"]
    for tenant, scopes in [
        (uuid4(), grant),
        (t, ["devices:read", "alerts:read"]),
        (t, ["msp:evidence"]),
        (t, grant + ["devices:read"]),
        (t, ["msp:evidence", f"site:{uuid4()}"]),
        (t, grant),
    ]:
        db.scalar.return_value = None
        user = CurrentUser(uuid4(), tenant, "api_key", scopes)
        with pytest.raises(HTTPException) as exc:
            await events.site_search(t, s, events.EvidenceSearch(term="alert"), user, db)
        assert exc.value.status_code == (404 if tenant == t and scopes == grant else 403)
    db.execute.assert_not_awaited()
    search.assert_not_awaited()
