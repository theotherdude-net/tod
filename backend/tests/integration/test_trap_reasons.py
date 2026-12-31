"""An inform the collector refused is reported as its own kind of loss."""

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.services.collector_health import decode, receive

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2026, 1, 1, tzinfo=UTC)


async def test_unsupported_inform_is_counted_for_its_device(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    db = admin_session
    tenant = await create_test_tenant(db)
    device = await create_test_device(db, tenant.id, ip_address="192.0.2.1")
    key = uuid4()
    await db.execute(
        text("""INSERT INTO telemetry_bindings
        (id,tenant_id,device_id,collector,path,listener,protocol,address,enabled)
        VALUES (:key,:owner,:device,'main','local','trap','trap','192.0.2.1',true)"""),
        dict(key=key, owner=tenant.id, device=device.id),
    )
    await db.commit()
    drop = dict(
        binding_id=str(key), revision=1, source="trap", reason="unsupported_inform", count=3
    )
    body = dict(boot_id=str(uuid4()), started=NOW.isoformat(), seq=1, drops=[drop])
    assert await receive(service_engine, decode(json.dumps(body).encode()), NOW)
    assert (
        await db.execute(
            text("""SELECT tenant_id,device_id,stream,dropped_samples,reason
              FROM ingest_gaps WHERE kind='collector_drop'""")
        )
    ).one() == (tenant.id, device.id, "trap", 3, "unsupported_inform")
