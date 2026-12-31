"""One atomic inventory per successful cycle. No controller IO in a DB transaction."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from sqlalchemy import text

from .managed_sites import configured
from . import proxmox
from app.database import AsyncSessionLocal, AdminAsyncSessionLocal, set_tenant_context
from .unifi import UniFi, IntegrationError

log = logging.getLogger(__name__)
SCOPE = "tenant_id=:tenant AND provider=:provider AND integration_id=:binding AND site_id=:site"


def scope(b, provider=None):
    provider = provider or ("proxmox" if isinstance(b, proxmox.Cluster) else "unifi")
    return dict(tenant=b.tenant_id, provider=provider, binding=b.id, site=b.site_id)


async def save(db, key, at, rows):
    await set_tenant_context(db, str(key["tenant"]))
    result = await db.execute(
        text("""INSERT INTO integration_observations
    (tenant_id,provider,integration_id,site_id,subject,observed_at,payload)
    VALUES (:tenant,:provider,:binding,:site,:subject,:at,CAST(:payload AS jsonb))
    ON CONFLICT DO NOTHING"""),
        [
            dict(**key, subject=name, at=at, payload=json.dumps(data, allow_nan=False))
            for name, data in rows.items()
        ],
    )
    return result.rowcount


async def read(db, key, subject=None, limit=1):
    await set_tenant_context(db, str(key["tenant"]))
    if subject is None:
        query = f"""SELECT DISTINCT ON(subject) subject, observed_at, payload FROM integration_observations
        WHERE {SCOPE} ORDER BY subject, observed_at DESC"""
    else:
        query = f"""SELECT subject, observed_at, payload FROM integration_observations
        WHERE {SCOPE} AND subject=:subject ORDER BY observed_at DESC LIMIT :limit"""
        key = dict(**key, subject=subject, limit=limit)
    return (await db.execute(text(query), key)).mappings().all()


async def collect(adapter):
    devices = {}
    total = None
    while True:
        page = await adapter.inventory(len(devices), 100)
        if total is None:
            total = page.total
        if total != page.total or total > 5000:
            raise IntegrationError("Inventory changed or exceeds 5000 devices.")
        for d in page.devices:
            sid = d.identity.source_id
            if sid in devices:
                raise IntegrationError("Inventory changed during synchronization.")
            devices[sid] = d
        if page.next_offset is None:
            break
    if len(devices) != total:
        raise IntegrationError("Incomplete inventory.")
    rows = {}

    async def enrich(sid, d):
        info = d.model_dump(mode="json")
        info.update(parent=None, sample=None, gaps=[])
        if d.status == "online":
            try:
                info["sample"] = (await adapter.latest(sid)).model_dump(mode="json")
            except IntegrationError:
                info["gaps"].append("statistics")
            try:
                info["parent"], info["interfaces"] = await adapter.details(sid)
                if info["interfaces"] is None:
                    info["gaps"].append("interfaces")
            except IntegrationError:
                info["gaps"].append("topology")
        rows[sid] = info

    items = list(devices.items())
    for i in range(0, total, 3):
        await asyncio.gather(*(enrich(*pair) for pair in items[i : i + 3]))
    rows["inventory"] = {"ids": list(devices)}
    rows["health"] = {
        "count": total,
        "partial": sum(bool(r.get("gaps")) for r in rows.values()),
    }
    return rows


async def client_counts(adapter):
    seen = set()
    counts = {}
    offset = wired = wireless = 0
    total = None
    for _ in range(100):
        page = await adapter.clients(offset, 100)
        if total is None:
            total = page.totalCount
        offset += len(page.data)  # Teleport sessions can lack IDs but still occupy rows.
        if total != page.totalCount or offset > total:
            raise IntegrationError("Client list changed")
        for client in page.data:
            if client.id is None:
                continue
            if client.id in seen:
                raise IntegrationError("Client list changed")
            seen.add(client.id)
            if client.type == "WIRELESS":
                wireless += 1
                key = str(client.uplinkDeviceId)
                counts[key] = counts.get(key, 0) + 1
            elif client.type == "WIRED":
                wired += 1
        if offset == total:
            return dict(total=total, wired=wired, wireless=wireless, counts=counts)
    raise IntegrationError("Client pagination limit")


async def sync(b, at):
    key = scope(b)
    acquired = datetime.now(UTC)
    async with AsyncSessionLocal.begin() as db:
        if not await save(db, key, at, {"claim": {}}):
            return
    if isinstance(b, proxmox.Cluster):
        try:
            async with AsyncSessionLocal.begin() as db:
                previous = {r["subject"]: r for r in await read(db, key)}
            async with asyncio.timeout(45):
                rows = await proxmox.snapshot(proxmox.Proxmox(b), previous)
        except (IntegrationError, TimeoutError) as exc:
            rows = {"health": {"error": str(exc) or "Proxmox sync timed out"}}
        async with AsyncSessionLocal.begin() as db:
            await save(db, key, acquired, rows)
            events = await proxmox.project(db, b, rows, acquired) if "inventory" in rows else []
        await proxmox.notify_guests(b.tenant_id, events)
        return
    try:
        async with asyncio.timeout(270):
            adapter = UniFi(b)
            rows = await collect(adapter)
            try:
                async with asyncio.timeout(45):
                    rows["clients"] = await client_counts(adapter)
            except (IntegrationError, TimeoutError):
                rows["clients"] = {"unavailable": True}
    except (IntegrationError, TimeoutError) as exc:
        rows = {"health": {"error": str(exc) or "Sync timed out"}}
    async with AsyncSessionLocal.begin() as db:
        if "inventory" in rows and b.snmp_links:
            await set_tenant_context(db, str(b.tenant_id))
            await reconcile(db, b, rows, acquired)
            rows["health"]["partial"] = sum(bool(r.get("gaps")) for r in rows.values())
        await save(db, key, acquired, rows)
    if b.project_status:
        from app.services.alert_evaluator import evaluate, evaluate_offline, evaluate_online

        for info in rows.values():
            linked = info.get("linked_device")
            if not linked:
                continue
            try:
                if info["status"] == "offline":
                    await evaluate_offline(linked, str(b.tenant_id))
                elif info["status"] == "online":
                    await evaluate_online(linked, str(b.tenant_id))
                    sample = info.get("sample") or {}
                    await evaluate(linked, str(b.tenant_id), "integration", sample)
            except Exception:
                log.exception("Controller alert evaluation failed for %s", linked)


async def monitor():
    while True:
        started = asyncio.get_running_loop().time()
        now = datetime.now(UTC)
        at = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
        try:
            async with AdminAsyncSessionLocal.begin() as db:
                await db.execute(
                    text(
                        "DELETE FROM integration_observations WHERE observed_at < now()-interval '7 days'"
                    )
                )
            entries = await configured(None)
            try:
                entries.extend(await proxmox.configured(None))
            except IntegrationError:
                log.error("Check the Proxmox bindings file")
            for entry in entries:
                if entry.monitor:
                    try:
                        await sync(entry, at)
                    except Exception:
                        log.error("Sync failed for binding %s", entry.id)
        except Exception:
            log.error("Check integration storage and binding configuration")
        await asyncio.sleep(max(1, 300 - (asyncio.get_running_loop().time() - started)))


async def reconcile(db, b, rows, acquired=None):
    """Only explicit SNMP mappings can generate native alert events."""
    for source, target in b.snmp_links.items():
        sid = str(source)
        info = rows.get(sid)
        if not info or info["status"] == "unknown":
            continue
        params = dict(device=target, tenant=b.tenant_id, metric=f"unifi_offline:{b.id}:{sid}")
        if not await db.scalar(
            text("""SELECT id FROM devices WHERE id=:device
                AND tenant_id=:tenant AND device_type='snmp' FOR UPDATE"""),
            params,
        ):
            info["gaps"].append("SNMP mapping")
            continue
        info["linked_device"] = str(target)
        if getattr(b, "project_status", False):
            sample = info.get("sample") or {}
            await db.execute(
                text("""UPDATE devices SET status=:state, model=:model,
                    firmware_version=:firmware, last_cpu_load=:cpu, last_memory_used_pct=:memory,
                    uptime_seconds=:uptime,
                    last_seen=CASE WHEN :online THEN :at ELSE last_seen END
                    WHERE id=:device AND tenant_id=:tenant AND device_type='snmp'
                    AND credential_profile_id IS NULL
                    AND ((encrypted_credentials_transit IS NULL AND encrypted_credentials IS NULL)
                        OR EXISTS (SELECT 1 FROM snmp_profiles p
                            WHERE p.id=devices.snmp_profile_id AND p.tenant_id=devices.tenant_id
                            AND jsonb_typeof(p.profile_data->'supplemental_ports')='object'
                            AND p.profile_data->'supplemental_ports'<>'{}'::jsonb))
                    AND (last_seen IS NULL OR last_seen<=:at)"""),
                dict(
                    **params,
                    state=info["status"],
                    online=info["status"] == "online",
                    model=info.get("model"),
                    firmware=info.get("firmware"),
                    cpu=round(sample["cpu_percent"])
                    if sample.get("cpu_percent") is not None
                    else None,
                    memory=round(sample["memory_percent"])
                    if sample.get("memory_percent") is not None
                    else None,
                    uptime=sample.get("uptime_seconds"),
                    at=acquired or datetime.now(UTC),
                ),
            )
        if info["status"] == "offline" and not getattr(b, "project_status", False):
            await db.execute(
                text("""INSERT INTO alert_events
                (device_id,tenant_id,status,severity,metric,message)
                SELECT :device,:tenant,'firing','critical',:metric,'UniFi reports this device offline'
                WHERE NOT EXISTS (SELECT 1 FROM alert_events WHERE device_id=:device
                AND tenant_id=:tenant AND metric=:metric AND status='firing' AND resolved_at IS NULL)"""),
                params,
            )
        else:
            await db.execute(
                text("""UPDATE alert_events SET status='resolved', resolved_at=now()
                WHERE device_id=:device AND tenant_id=:tenant AND metric=:metric
                AND status='firing' AND resolved_at IS NULL"""),
                params,
            )
