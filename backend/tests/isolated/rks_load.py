"""Exercise the real API handler and RKS on synthetic events in temporary tables."""

import asyncio
from statistics import median
from time import perf_counter
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import text

from app.database import AsyncSessionLocal, set_tenant_context
from app.routers.events import CurrentUser, EvidenceSearch, search_evidence


async def worker():
    tenant = uuid4()
    user = CurrentUser(uuid4(), tenant, "tenant_admin")
    async with AsyncSessionLocal() as db:
        await set_tenant_context(db, str(tenant))
        for statement in (
            """CREATE TEMP TABLE devices ON COMMIT DROP AS
               SELECT gen_random_uuid() id, cast(:t AS uuid) tenant_id, 'lab-'||n hostname,
                      null::uuid AS site_id, n
               FROM generate_series(1,1000) n""",
            """CREATE TEMP TABLE alert_events ON COMMIT DROP AS
               SELECT gen_random_uuid() id, id device_id, tenant_id, 'critical' severity,
               'offline' metric, now()-n*interval '1 minute' fired_at,
               now()-(n-1)*interval '1 minute' resolved_at FROM pg_temp.devices""",
            """CREATE TEMP TABLE incident_notes ON COMMIT DROP AS
               SELECT gen_random_uuid() id, id alert_id, tenant_id, now() created_at,
                 true resolution, true share_evidence, 'Replaced cable' body
               FROM pg_temp.alert_events""",
            """INSERT INTO pg_temp.incident_notes
               SELECT gen_random_uuid(), id, tenant_id, now(), false, false, 'Team only'
               FROM pg_temp.alert_events""",
            """INSERT INTO pg_temp.alert_events
               SELECT gen_random_uuid(), device_id, gen_random_uuid(), 'critical', 'foreign',
                      now(), null FROM pg_temp.alert_events""",
        ):
            await db.execute(text(statement), {"t": tenant})
        devices = (
            (await db.execute(text("SELECT id FROM pg_temp.devices ORDER BY n"))).scalars().all()
        )
        assert len(devices) == 1000
        times = []
        for device in [None, *devices[::100], devices[-1]]:
            start = perf_counter()
            result = await search_evidence(
                tenant, EvidenceSearch(term="cable", device_id=device), user, db
            )
            times.append(round((perf_counter() - start) * 1000, 1))
            rows = result["items"]
            assert "foreign" not in str(rows) and "Team only" not in str(rows)
            assert all(rows[i]["kind"] == "team_resolution" for i in result["matches"])
            if device:
                assert len(result["matches"]) == 1 and len(rows) == 3
                assert all(row["device_id"] == device for row in rows)
            else:
                assert len(rows) == 200 and result["more"] and result["matches"]
        await db.rollback()
        return times


async def main():
    # Synthetic users have no production audit identity.
    with patch("app.routers.events.log_action", new_callable=AsyncMock):
        times = sorted(sum(await asyncio.gather(*(worker() for _ in range(4))), []))
    print(
        {
            "requests": len(times),
            "median_ms": median(times),
            "p95_ms": times[int(0.95 * len(times))],
        }
    )


if __name__ == "__main__":
    asyncio.run(main())
