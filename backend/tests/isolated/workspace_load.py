"""Run with python -m tests.isolated.workspace_load TENANT_UUID in the staging API."""

import asyncio
import statistics
import sys
import time
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from app.database import AsyncSessionLocal, get_db, set_tenant_context
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers.metrics import router

FIXTURE = """
CREATE TEMP TABLE devices ON COMMIT DROP AS
SELECT md5(n::text)::uuid AS id, 'lab-'||n AS hostname,
 '192.0.2.'||(n%250+1) AS ip_address,
 CASE WHEN n%23=0 THEN 'offline' WHEN n%37=0 THEN 'unknown' ELSE 'online' END AS status,
 'model-'||(n%15) AS model, now() AS last_seen,
 (ARRAY['routeros','snmp','snmp','proxmox'])[1+n%4] AS device_type,
 CASE WHEN n%4=2 THEN md5('site')::uuid END AS unifi_site_id,
 n*600 AS uptime_seconds,n%100 AS last_cpu_load,n%87 AS last_memory_used_pct,
 null::float AS latitude,null::float AS longitude,null::uuid AS site_id,
 null::timestamptz AS backup_failed_at,
 CASE WHEN n BETWEEN 2 AND 800 THEN md5('1')::uuid
      WHEN n>800 AND n%10<>1 THEN md5((n-n%10+1)::text)::uuid END AS upstream_id,
 CAST(:t AS uuid) AS tenant_id
 FROM generate_series(1,1000) n
"""


async def worker(tenant):
    app = FastAPI()
    app.include_router(router)
    user = CurrentUser(uuid4(), tenant, "tenant_admin")
    times = []
    sizes = {}
    async with AsyncSessionLocal() as db:
        await set_tenant_context(db, str(tenant))
        await db.execute(text(FIXTURE), dict(t=tenant))
        await db.execute(text("ANALYZE pg_temp.devices"))
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: user
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:

            async def request(**payload):
                start = time.perf_counter()
                r = await client.post(
                    "/fleet/workspace", params={"tenant_id": str(tenant)}, json=payload
                )
                times.append((time.perf_counter() - start) * 1000)
                r.raise_for_status()
                obj = r.json()
                assert obj["total"] == 1000
                mode = payload["mode"]
                sizes[mode] = max(sizes.get(mode, 0), len(r.content))
                return obj

            baseline = await client.get(f"/tenants/{tenant}/fleet/summary")
            assert len(baseline.json()) == 1000
            ids = set()
            for i in range(67):
                result = await request(mode="devices", page=i)
                ids.update(d["id"] for d in result["directory"]["items"])
                if i % 4 == 0:
                    match = await request(mode="devices", term="lab-1000")
                    assert match["matches"] == 1
                    assert (await request(mode="devices", issues=True))["matches"] == 69
                    assert len((await request(mode="overview"))["items"]) == 25
                    tree = await request(mode="network", page=i % 4)
                    assert len(tree["branches"]["items"]) <= 6
            assert len(ids) == 1000
        await db.rollback()
    return times, sizes, len(baseline.content)


async def main(tenant):
    start = time.perf_counter()
    runs = await asyncio.gather(*(worker(tenant) for _ in range(4)))
    seconds = time.perf_counter() - start
    times = sorted(t for run in runs for t in run[0])
    print(
        f"{len(times)} requests in {seconds:.1f}s, median {statistics.median(times):.1f}ms p95 {times[int(0.95 * len(times))]:.1f}ms"
    )
    print("max bytes", runs[0][1], "baseline", runs[0][2])


if __name__ == "__main__":
    asyncio.run(main(UUID(sys.argv[1])))
