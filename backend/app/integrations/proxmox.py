"""Read-only Proxmox VE cluster resources. One bounded request per inventory."""

import asyncio
import json
import ssl
import math
import stat
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid5

import httpx
from pydantic import PrivateAttr, SecretStr
from sqlalchemy import text
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, model_validator

from .sdk import DeviceRecord, Identity, IntegrationError, InventoryPage, Sample, capabilities


class Cluster(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: UUID
    id: UUID
    label: str = Field(min_length=1, max_length=100)
    origin: HttpUrl
    token_file: Path
    ca_file: Path | None = None
    monitor: bool = True
    _encrypted: SecretStr | None = PrivateAttr(None)
    _preview: SecretStr | None = PrivateAttr(None)
    _pem: str | None = PrivateAttr(None)

    @property
    def site_id(self) -> UUID:
        return self.id

    @model_validator(mode="after")
    def validate_endpoint(self):
        o = self.origin
        if (
            o.scheme != "https"
            or o.path != "/"
            or any(x is not None for x in (o.username, o.password, o.query, o.fragment))
        ):
            raise ValueError("Expected an HTTPS origin")
        if not self.token_file.is_absolute() or (self.ca_file and not self.ca_file.is_absolute()):
            raise ValueError("Use absolute paths")
        return self


def bindings(path: str, tenant: UUID | None):
    if not path:
        return []
    try:
        items = TypeAdapter(list[Cluster]).validate_json(Path(path).read_bytes())
        if len({b.id for b in items}) != len(items) or len(items) > 100:
            raise ValueError()
        return [b for b in items if tenant is None or tenant == b.tenant_id]
    except (ValueError, OSError):
        raise IntegrationError("Check the Proxmox bindings file.") from None


def number(value):
    if type(value) in (int, float) and 0 <= value <= 2**64 - 1 and math.isfinite(value):
        return value
    return None


def percent(used, total):
    if number(used) is None or not number(total) or used > total:
        return None
    return round(used / total * 100, 3)


class Proxmox:
    def __init__(self, binding: Cluster, transport=None):
        self.binding = binding
        self.transport = transport
        self.resources = None

    def _connection(self, token=None):
        b = self.binding
        if token is None:
            mode = b.token_file.stat().st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise ValueError()
            token = b.token_file.read_text().strip()
        if (
            not token.isascii()
            or not token.isprintable()
            or "!" not in token
            or not token.partition("=")[2]
            or " " in token
        ):
            raise ValueError()
        return ssl.create_default_context(cafile=b.ca_file, cadata=b._pem), {
            "Authorization": "PVEAPIToken=" + token
        }

    async def _fetch(self):
        try:
            from app.services.crypto import decrypt_credentials_transit

            b = self.binding
            token = b._preview.get_secret_value() if b._preview else None
            if b._encrypted:
                token = await decrypt_credentials_transit(
                    b._encrypted.get_secret_value(), str(b.tenant_id)
                )
            ctx, headers = await asyncio.to_thread(self._connection, token)
            async with httpx.AsyncClient(
                verify=ctx,
                transport=self.transport,
                trust_env=False,
                follow_redirects=False,
                timeout=12,
            ) as client:
                async with client.stream(
                    "GET", str(self.binding.origin) + "api2/json/cluster/resources", headers=headers
                ) as response:
                    if response.status_code in (401, 403):
                        raise IntegrationError(
                            "Proxmox denied access. Check the API token and audit permissions."
                        )
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 8 * 1024 * 1024:
                            raise ValueError()
            data = json.loads(body)["data"]
            if not isinstance(data, list):
                raise ValueError()
            result = {}
            for r in data:
                if not isinstance(r, dict):
                    raise ValueError()
                kind = r.get("type")
                if kind not in ("qemu", "lxc", "storage", "node") or r.get("template"):
                    continue
                raw = r["id"]
                if not isinstance(raw, str) or not raw.startswith(kind + "/") or len(raw) > 255:
                    raise ValueError()
                sid = str(uuid5(self.binding.id, raw))
                if sid in result or len(result) >= 5000:
                    raise ValueError()
                result[sid] = r
            if not result:
                raise IntegrationError("No visible Proxmox resources. Check audit permissions.")
            self.at = datetime.now(UTC)
            return dict(sorted(result.items(), key=lambda pair: pair[1]["id"]))
        except IntegrationError:
            raise
        except (ValueError, TypeError, KeyError, OSError, httpx.HTTPError):
            raise IntegrationError(
                "Could not read Proxmox resources. Check HTTPS, the CA and token file."
            ) from None

    async def _load(self):
        if self.resources is None:
            self.resources = await self._fetch()
        return self.resources

    def _identity(self, sid):
        b = self.binding
        return Identity(
            tenant_id=b.tenant_id,
            provider="proxmox",
            integration_id=b.id,
            site_id=b.site_id,
            source_id=sid,
        )

    def _record(self, sid, r):
        kind = r["type"]
        label = {
            "node": "Node",
            "qemu": "Virtual machine",
            "lxc": "Container",
            "storage": "Storage",
        }[kind]
        state = str(r.get("status") or "unknown")[:64]
        status = {
            "running": "online",
            "online": "online",
            "available": "online",
            "offline": "offline",
            "stopped": "offline",
            "unavailable": "offline",
        }.get(state, "unknown")
        name = (
            r.get("storage")
            if kind == "storage"
            else r.get("node")
            if kind == "node"
            else r.get("name")
        )
        return DeviceRecord(
            identity=self._identity(sid),
            name=str(name or r["id"])[:255],
            model=label,
            status=status,
            source_state=state,
            capabilities=capabilities("proxmox"),
        )

    async def inventory(self, offset: int, limit: int):
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid page bounds")
        resources = await self._load()
        rows = [self._record(sid, r) for sid, r in list(resources.items())[offset : offset + limit]]
        end = offset + len(rows)
        return InventoryPage(
            devices=rows, total=len(resources), next_offset=end if end < len(resources) else None
        )

    async def latest(self, source_id: str):
        r = (await self._load()).get(source_id)
        if not r:
            raise IntegrationError("Unknown Proxmox resource.")
        return Sample(
            identity=self._identity(source_id),
            retrieved_at=self.at,
            uptime_seconds=number(r.get("uptime")),
            cpu_percent=percent(r.get("cpu"), 1),
            memory_percent=percent(r.get("mem"), r.get("maxmem")),
        )

    async def details(self, source_id):
        return self.extra(source_id)["parent"], []

    def extra(self, sid):
        r = self.resources[sid]
        node = r.get("node")
        parent = (
            str(uuid5(self.binding.id, "node/" + str(node)))
            if node and r["type"] != "node"
            else None
        )
        guest = r["type"] in ("qemu", "lxc")
        return dict(
            resource_id=r["id"],
            kind=r["type"],
            node=str(node)[:255] if node else None,
            parent=parent if parent in self.resources else None,
            disk_bytes=None if guest else number(r.get("disk")),
            capacity_bytes=number(r.get("maxdisk")),
            memory_bytes=number(r.get("maxmem")),
            rx_bytes=number(r.get("netin")),
            tx_bytes=number(r.get("netout")),
        )


async def snapshot(adapter, previous):
    from .observations import collect

    rows = await collect(adapter)
    for sid in rows["inventory"]["ids"]:
        info = rows[sid]
        info.update(adapter.extra(sid))
        if info["kind"] == "storage" and (info["disk_bytes"] is None or not info["capacity_bytes"]):
            info["gaps"].append("storage")
        if info["status"] == "unknown":
            info["gaps"].append("state")
        sample = info["sample"]
        if sample and info["kind"] != "storage":
            for field in ("cpu_percent", "memory_percent", "uptime_seconds"):
                if sample[field] is None:
                    info["gaps"].append(field)
        if not sample or sid not in previous:
            continue
        old = previous[sid]["payload"]
        last = old.get("sample")
        if not last or info["parent"] != old.get("parent") or info["name"] != old.get("name"):
            continue
        elapsed = (adapter.at - datetime.fromisoformat(last["retrieved_at"])).total_seconds()
        if (
            not 0 < elapsed <= 600
            or sample["uptime_seconds"] is None
            or last["uptime_seconds"] is None
            or sample["uptime_seconds"] < last["uptime_seconds"]
        ):
            continue
        for direction in ("rx", "tx"):
            key = direction + "_bytes"
            if old.get(key) is not None and info[key] is not None and info[key] >= old[key]:
                sample[direction + "_bps"] = (info[key] - old[key]) * 8 / elapsed
    rows["health"]["partial"] = sum(bool(r.get("gaps")) for r in rows.values())
    return rows


async def configured(tenant):
    from app.database import AdminAsyncSessionLocal
    from app.config import settings

    files = await asyncio.to_thread(bindings, settings.TOD_PROXMOX_FILE, None)
    occupied = {str(b.origin) for b in files}
    ids = {b.id for b in files}
    result = [b for b in files if tenant is None or b.tenant_id == tenant]
    query = "SELECT * FROM proxmox_sites"
    if tenant is not None:
        query += " WHERE tenant_id=:tenant"
    async with AdminAsyncSessionLocal.begin() as db:
        rows = (await db.execute(text(query), dict(tenant=tenant))).mappings().all()
    for r in rows:
        if r["origin"] in occupied or r["id"] in ids:
            continue
        b = Cluster(
            **{k: r[k] for k in ("label", "id", "tenant_id", "origin")}, token_file="/dev/null"
        )
        b._pem = r["ca_pem"]
        b._encrypted = SecretStr(r["encrypted_key"])
        result.append(b)
    return result


async def links(db, b, lock=False):
    from app.database import set_tenant_context

    await set_tenant_context(db, str(b.tenant_id))
    query = """SELECT id,hostname,proxmox_source_id,proxmox_alerts,proxmox_seen FROM devices
        WHERE tenant_id=:tenant AND proxmox_id=:site AND device_type='proxmox'
        ORDER BY id"""
    if lock:
        query += " FOR UPDATE"
    result = await db.execute(text(query), dict(tenant=b.tenant_id, site=b.id))
    return {str(r.proxmox_source_id): r for r in result}


def transition(enabled, state):
    if not enabled or state == "running":
        return "resolve"
    if state in ("stopped", "paused", "suspended"):
        return "fire"
    return None


async def notify_guests(tenant_id, events):
    """Deliver committed guest transitions through tenant-approved channels."""
    if not events:
        return
    from app.services.alert_evaluator import _get_channels_for_tenant, _dispatch_async
    import logging

    try:
        channels = [
            channel
            for channel in await _get_channels_for_tenant(str(tenant_id))
            if channel["channel_type"] in ("email", "webhook")
            and channel["tenant_id"] == str(tenant_id)
        ]
        if channels:
            for hostname, event in events:
                await _dispatch_async(event, channels, hostname)
    except Exception:
        logging.getLogger(__name__).warning(
            "Guest notification lookup failed for tenant %s", tenant_id
        )


async def project(db, b, rows, at):
    from app.services.alert_evaluator import _is_device_in_maintenance

    current = await links(db, b, True)
    events = []
    for sid, link in current.items():
        if link.proxmox_seen and link.proxmox_seen > at:
            continue
        d = rows.get(sid, {})
        sample = d.get("sample") or {}
        host = current.get(d.get("parent"))
        params = dict(tenant=b.tenant_id, device=link.id)
        await db.execute(
            text("""UPDATE devices SET status=:status, upstream_id=:host,
            last_cpu_load=:cpu,last_memory_used_pct=:memory, uptime_seconds=:uptime,
            proxmox_seen=:at,last_seen=CASE WHEN :online THEN :at ELSE last_seen END
            WHERE id=:device AND tenant_id=:tenant"""),
            dict(
                **params,
                host=host.id if host else None,
                status=d.get("status", "unknown"),
                online=d.get("status") == "online",
                at=at,
                uptime=sample.get("uptime_seconds"),
                cpu=sample.get("cpu_percent"),
                memory=sample.get("memory_percent"),
            ),
        )
        if d.get("kind") not in ("qemu", "lxc"):
            continue
        state = d.get("source_state")
        action = transition(link.proxmox_alerts, state)
        if action == "fire":
            message = f"Proxmox reports {d['resource_id']} {state}. Expected running."
            changed = await db.scalar(
                text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,message)
                SELECT :device,:tenant,'firing','critical','proxmox_guest_stopped',:message
                WHERE NOT EXISTS (SELECT 1 FROM alert_events WHERE device_id=:device AND tenant_id=:tenant
                AND metric='proxmox_guest_stopped' AND status='firing' AND resolved_at IS NULL)
                RETURNING CASE WHEN maintenance_end IS NULL THEN fired_at END"""),
                dict(**params, message=message),
            )
            status = "firing"
        elif action == "resolve":
            changed = await db.scalar(
                text("""UPDATE alert_events SET status='resolved',resolved_at=now()
                WHERE device_id=:device AND tenant_id=:tenant AND metric='proxmox_guest_stopped'
                AND status='firing' AND resolved_at IS NULL RETURNING CASE WHEN maintenance_end IS NULL THEN resolved_at END"""),
                params,
            )
            if not link.proxmox_alerts:
                continue
            status = "resolved"
            message = f"Proxmox reports {d['resource_id']} running again."
        else:
            continue
        if changed and not await _is_device_in_maintenance(str(b.tenant_id), str(link.id)):
            events.append(
                (
                    link.hostname,
                    dict(
                        device_id=str(link.id),
                        status=status,
                        severity="critical",
                        metric="proxmox_guest_stopped",
                        message=message,
                        fired_at=changed.isoformat(),
                        value=state,
                        threshold="running",
                    ),
                )
            )
    return events


async def enroll(db, b, rows, selected, alerts, at):
    from .observations import save, scope
    from app.database import set_tenant_context

    await set_tenant_context(db, str(b.tenant_id))
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), dict(scope=str(b.tenant_id))
    )
    if b._encrypted and not any(entry.id == b.id for entry in await configured(b.tenant_id)):
        raise IntegrationError("Connection has been removed.")
    current = await links(db, b, True)
    eligible = {
        sid for sid in rows["inventory"]["ids"] if rows[sid]["kind"] in ("node", "qemu", "lxc")
    }
    if (
        not selected <= eligible
        or not alerts <= selected
        or any(rows[s]["kind"] == "node" for s in alerts)
    ):
        raise IntegrationError("Selection changed. Review the cluster again.")
    for sid in sorted(selected):
        params = dict(tenant=b.tenant_id, site=b.id, sid=UUID(sid), enabled=sid in alerts)
        if sid in current:
            await db.execute(
                text("""UPDATE devices SET proxmox_alerts=:enabled
                WHERE tenant_id=:tenant AND proxmox_id=:site AND proxmox_source_id=:sid"""),
                params,
            )
            continue
        d = rows[sid]
        for name in (d["name"], d["name"][:216] + " - " + sid):
            uid = await db.scalar(
                text("""INSERT INTO devices
            (tenant_id,hostname,ip_address,device_type,model,proxmox_id,proxmox_source_id,proxmox_alerts)
            VALUES (:tenant,:name,'','proxmox',:model,:site,:sid,:enabled)
            ON CONFLICT (tenant_id,hostname) DO NOTHING RETURNING id"""),
                dict(
                    **params,
                    name=name,
                    model="Proxmox " + d["model"] + " · " + d["resource_id"][:200],
                ),
            )
            if uid:
                break
        else:
            raise IntegrationError("Fleet name in use. Rename the conflicting device first.")
    await save(db, scope(b), at, rows)
    events = await project(db, b, rows, at)
    return len(selected - current.keys()), events
