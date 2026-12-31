from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.routers import events


@pytest.mark.asyncio
async def test_timeline_uses_recorded_events_only(monkeypatch):
    monkeypatch.setattr(events, "_check_tenant_access", AsyncMock())
    db = Mock()
    db.execute = AsyncMock()
    now = datetime.now(UTC)
    alert = Mock()
    alert.fetchall.return_value = [
        (
            uuid4(),
            "resolved",
            "critical",
            "offline",
            "offline",
            now - timedelta(minutes=4),
            uuid4(),
            "test",
            now,
        ),
        (
            uuid4(),
            "firing",
            "critical",
            "agent:abc:offline",
            "agent:abc:offline",
            now,
            uuid4(),
            "test",
            None,
        ),
    ]
    backup = Mock()
    backup.fetchall.return_value = []
    db.execute.side_effect = [alert, backup]
    assert await events.list_events(uuid4(), 50, "status_change", Mock(), db) == []
    db.execute.assert_not_called()
    rows = await events.list_events(uuid4(), 50, None, Mock(), db)
    assert rows[0]["title"] == "test recovered after 4 min"
    assert rows[0]["timestamp"] == now.isoformat()
    assert rows[0]["severity"] == "info"
    assert "agent:" not in str(rows)
    assert db.execute.await_count == 2
