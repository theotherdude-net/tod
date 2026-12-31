from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from app.routers import agents
from app.integrations.sdk import capabilities
from app.services.alert_evaluator import _extract_metrics


def test_vendor_capabilities_and_units():
    for provider in ("routeros", "snmp", "unifi"):
        assert {"traffic", "health", "reports", "alerts"} <= set(capabilities(provider))
    assert "terminal" not in capabilities("unifi")
    assert "site_configuration" not in capabilities("snmp")
    assert _extract_metrics(
        "integration", {"cpu_percent": 0, "memory_percent": None, "tx_bps": 124}
    ) == {"cpu_load": 0.0, "tx_bps": 124.0}


@pytest.mark.asyncio
async def test_agent_requires_current_tenant_and_pinned_address():
    device = uuid4()
    tenant = uuid4()
    with pytest.raises(HTTPException) as denied:
        agents.admin(tenant, SimpleNamespace(is_super_admin=False, tenant_id=uuid4()))
    assert denied.value.status_code == 403
    db = AsyncMock()
    db.execute.return_value = []
    with pytest.raises(HTTPException):
        await agents.targets(db, tenant, agents.Tasks(devices=[device]))
    a = SimpleNamespace(tenant_id=tenant, targets={str(device): "192.0.2.1"})
    db.execute.return_value = [SimpleNamespace(id=device, ip_address="192.0.2.2")]
    assert await agents.approved(db, a) == {}
    db.execute.return_value = [SimpleNamespace(id=device, ip_address="192.0.2.1")]
    assert await agents.approved(db, a) == a.targets
