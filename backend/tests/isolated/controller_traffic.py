"""Exercise controller traffic on migrated staging with transaction-local fixtures."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text

from app.database import AsyncSessionLocal, set_tenant_context
from app.middleware.tenant_context import CurrentUser
from app.routers.metrics import device_interface_metrics


async def main():
    tenant, device, cluster, subject, ap = (uuid4() for _ in range(5))
    user = CurrentUser(uuid4(), tenant, "tenant_admin")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with AsyncSessionLocal() as db:
        await set_tenant_context(db, str(tenant))
        await db.execute(
            text("""
            CREATE TEMP TABLE devices ON COMMIT DROP AS
            SELECT CAST(:d AS uuid) id, CAST(:t AS uuid) tenant_id, 'proxmox' device_type,
                   CAST(:c AS uuid) proxmox_id, CAST(:s AS uuid) proxmox_source_id,
                   NULL::uuid snmp_profile_id
        """),
            dict(d=device, t=tenant, c=cluster, s=subject),
        )
        await db.execute(
            text("""
            CREATE TEMP TABLE integration_observations ON COMMIT DROP AS
            SELECT * FROM public.integration_observations WITH NO DATA
        """)
        )
        await db.execute(
            text("""
            INSERT INTO pg_temp.integration_observations
            (tenant_id,provider,integration_id,site_id,subject,observed_at,payload)
            VALUES (:t,:provider,:c,:site,:s,:at,jsonb_build_object(
                'linked_device', CAST(:link AS text),
                'sample', jsonb_build_object('rx_bps',CAST(:rx AS float),'tx_bps',0)))
        """),
            [
                dict(
                    t=tenant,
                    provider="proxmox",
                    c=cluster,
                    site=cluster,
                    s=str(subject),
                    at=start + timedelta(seconds=offset),
                    link=None,
                    rx=value,
                )
                | override
                for offset, value, override in [
                    (0, 10, {}),
                    (30, 20, {}),
                    (60, 200, {}),
                    (5, 99, dict(c=uuid4())),
                    (6, 99, dict(site=uuid4())),
                    (7, 99, dict(s=str(uuid4()))),
                    (8, 99, dict(t=uuid4())),
                    (9, 40, dict(provider="unifi", link=str(ap))),
                ]
            ],
        )

        async def rates(target, name=None):
            return await device_interface_metrics(
                tenant, target, start, start + timedelta(minutes=1), name, user, db
            )

        rows = await rates(device)
        assert len(rows) == 1 and rows == await rates(device, "Proxmox network")
        assert rows[0]["avg_rx_bps"] == 15 and rows[0]["max_rx_bps"] == 20
        assert rows[0]["avg_tx_bps"] == 0
        assert not await rates(device, "UniFi uplink")
        assert not await rates(ap, "Proxmox network")
        uplink = await rates(ap)
        assert len(uplink) == 1 and uplink[0]["avg_rx_bps"] == 40
        print("Controller traffic passed")


if __name__ == "__main__":
    asyncio.run(main())
