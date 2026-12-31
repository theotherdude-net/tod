"""Shared pytest configuration. Integration fixtures live in tests/integration/conftest.py."""

from unittest.mock import AsyncMock, Mock

import pytest


def pytest_configure(config):
    """Register custom markers."""
    config.addinivalue_line(
        "markers", "integration: marks tests as integration tests requiring PostgreSQL"
    )


@pytest.fixture
def isolated_health_checks(monkeypatch):
    """Run the report without the host's network settings, database or broker."""
    from app.services import event_publisher, system_checks

    monkeypatch.delenv("TOD_DEVICE_DENY_CIDRS", raising=False)
    monkeypatch.delenv("TOD_VPN_SITE_ROUTES", raising=False)
    monkeypatch.setattr(
        system_checks, "AdminAsyncSessionLocal", Mock(side_effect=RuntimeError("sensitive"))
    )
    monkeypatch.setattr(
        event_publisher, "_get_nats", AsyncMock(side_effect=RuntimeError("sensitive"))
    )
