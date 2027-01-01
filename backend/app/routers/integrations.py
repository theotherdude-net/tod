"""Integration previews and super admin controller setup."""

import asyncio
import re
from ipaddress import IPv4Address, IPv4Network
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from app.database import AdminAsyncSessionLocal
from app.integrations import unifi_config as config, site_operations as operations
from app.integrations.managed_sites import configured
from app.integrations.ports import (
    PortSetup,
    enroll,
    preview,
    add_controller_device,
    inventory_devices,
)
from app.services.audit_service import log_action
from app.services.crypto import encrypt_credentials_transit
from app.middleware.rbac import require_super_admin, require_human
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db, set_tenant_context
from app.integrations.native import NativeInventory
from app.integrations import proxmox
from app.integrations.sdk import (
    DeviceRecord,
    IntegrationError,
    InventoryPage,
    InventoryProvider,
    MetricsProvider,
    Sample,
)
from app.integrations.unifi import Binding, UniFi, bindings, Console, list_sites
from app.middleware.rate_limit import limiter
from app.middleware.rbac import require_tenant_admin_or_above
from app.middleware.tenant_context import CurrentUser

router = APIRouter(prefix="/tenants/{tenant_id}/integrations", tags=["integrations"])


class Source(BaseModel):
    id: UUID
    label: str
    site_id: UUID
    provider: str
    managed: bool = False
    local: bool = False


class Preview(InventoryPage):
    linked: dict[str, UUID] = Field(default_factory=dict)
    candidates: dict[str, list[DeviceRecord]]


async def sources(
    tenant_id: UUID, user: CurrentUser = Depends(require_tenant_admin_or_above)
) -> list[Binding]:
    if not user.is_super_admin and user.tenant_id != tenant_id:
        raise HTTPException(403, "Access denied")
    try:
        return await configured(tenant_id)
    except IntegrationError as exc:
        raise HTTPException(503, str(exc)) from None


def provider(integration_id: UUID, entries: list[Binding] = Depends(sources)) -> UniFi:
    for item in entries:
        if item.id == integration_id:
            return UniFi(item)
    raise HTTPException(404, "Connected service not found")


async def clusters(tenant_id: UUID, entries=Depends(sources)):
    try:
        items = await proxmox.configured(tenant_id)
    except IntegrationError as exc:
        raise HTTPException(503, str(exc)) from None
    if {b.id for b in entries} & {b.id for b in items}:
        raise HTTPException(503, "Duplicate connected service ID.")
    return items


def reader(integration_id: UUID, entries=Depends(sources), pve=Depends(clusters)):
    for item in pve:
        if item.id == integration_id:
            return proxmox.Proxmox(item)
    return provider(integration_id, entries)


@router.get("")
async def list_integrations(
    entries: list[Binding] = Depends(sources), pve=Depends(clusters)
) -> list[Source]:
    return [
        Source(
            id=item.id,
            label=item.label,
            site_id=item.site_id,
            provider="unifi",
            managed=item._encrypted_key is not None,
            local=item.console_id is None,
        )
        for item in entries
    ] + [
        Source(
            id=b.id,
            site_id=b.site_id,
            label=b.label,
            provider="proxmox",
            managed=b._encrypted is not None,
        )
        for b in pve
    ]


@router.get("/{integration_id}/inventory")
@limiter.limit("30/minute")
async def inventory(
    request: Request,
    tenant_id: UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
    adapter: InventoryProvider = Depends(reader),
    db: AsyncSession = Depends(get_db),
) -> Preview:
    try:
        page = await adapter.inventory(offset, limit)
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None
    await set_tenant_context(db, str(tenant_id))
    candidates = await NativeInventory(db, tenant_id).candidates(page)
    links = adapter.binding.snmp_links if isinstance(adapter, UniFi) else {}
    return Preview(
        **page.model_dump(),
        candidates=candidates,
        linked={
            d.identity.source_id: links[UUID(d.identity.source_id)]
            for d in page.devices
            if links and UUID(d.identity.source_id) in links
        },
    )


@router.get("/{integration_id}/devices/{source_id}/latest")
@limiter.limit("60/minute")
async def latest(
    request: Request, source_id: UUID, adapter: MetricsProvider = Depends(reader)
) -> Sample:
    try:
        return await adapter.latest(str(source_id))
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/{integration_id}/clients")
@limiter.limit("30/minute")
async def clients(
    request: Request,
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
    adapter: UniFi = Depends(provider),
):
    try:
        return await adapter.clients(offset, limit)
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/{integration_id}/monitor")
async def snapshot(
    adapter: UniFi | proxmox.Proxmox = Depends(reader), db: AsyncSession = Depends(get_db)
):
    from app.integrations.observations import read, scope

    if not adapter.binding.monitor:
        return {"enabled": False}
    rows = {r["subject"]: r for r in await read(db, scope(adapter.binding))}
    inventory = rows.get("inventory")
    return {
        "enabled": True,
        "health": rows.get("health"),
        "synced": inventory["observed_at"] if inventory else None,
        "devices": [rows[s]["payload"] for s in inventory["payload"]["ids"] if s in rows]
        if inventory
        else [],
    }


@router.get("/{integration_id}/devices/{source_id}/history")
async def history(
    source_id: UUID,
    adapter: UniFi | proxmox.Proxmox = Depends(reader),
    db: AsyncSession = Depends(get_db),
):
    from app.integrations.observations import read, scope

    if not adapter.binding.monitor:
        raise HTTPException(404, "Monitoring disabled")
    return await read(db, scope(adapter.binding), str(source_id), 2016)


class UniFiSetup(BaseModel):
    console_id: str | None = Field(None, pattern=r"^[a-zA-Z0-9:_-]{1,200}$")
    local_ip: IPv4Address | None = None
    tls_name: str | None = Field(None, max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]*$")
    ca_pem: str = Field(default="", max_length=65536)
    api_key: SecretStr = Field(min_length=1, max_length=4096)
    site_id: UUID | None = None
    replace_id: UUID | None = None


def public_pem(value: str) -> str | None:
    pem = value.strip()
    if not pem:
        return None
    # Check each envelope once. The TLS client validates the certificates.
    *blocks, remainder = pem.split("-----END CERTIFICATE-----")
    if remainder or any(
        not re.fullmatch(r"-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\s]+", block.strip())
        for block in blocks
    ):
        raise HTTPException(422, "Only public CA certificates in PEM format are accepted.")
    return pem


async def check_links(console, current, sites):
    if not any(s.id == current.site_id for s in sites):
        raise HTTPException(409, "The new connection cannot see the original site.")
    candidate = Binding(
        **console.model_dump(),
        id=current.id,
        tenant_id=current.tenant_id,
        site_id=current.site_id,
        label=current.label,
    )
    candidate._setup_key = console._setup_key
    candidate._pem = console._pem
    candidate._tls_name = console._tls_name
    inventory = await inventory_devices(UniFi(candidate))
    found = {UUID(d.identity.source_id): d.name for d in inventory}
    if not current.snmp_links.keys() <= found.keys():
        raise HTTPException(409, "The controller is missing linked devices. No changes saved.")
    return [found[s] for s in current.snmp_links]


@router.post("/unifi/setup")
@limiter.limit("10/minute")
async def setup(
    request: Request,
    tenant_id: UUID,
    body: UniFiSetup,
    user: CurrentUser = Depends(require_super_admin),
):
    return await connect_unifi(tenant_id, body, user.user_id)


async def connect_unifi(tenant_id, body, actor):
    from app.services.device import require_allowed_address
    from app.database import AsyncSessionLocal

    key = body.api_key.get_secret_value()
    if not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(400, "Check the UniFi key.")
    if body.local_ip:
        if body.console_id or not any(
            body.local_ip in IPv4Network(n)
            for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ):
            raise HTTPException(422, "Use a private LAN address for the local controller.")
        async with AsyncSessionLocal.begin() as db:
            await set_tenant_context(db, str(tenant_id))
            await require_allowed_address(db, tenant_id, str(body.local_ip))
        console = Console(origin=f"https://{body.local_ip}", key_file="/dev/null")
        console._pem = public_pem(body.ca_pem)
        console._tls_name = body.tls_name
    else:
        if not body.console_id or body.ca_pem or body.tls_name:
            raise HTTPException(422, "Supply a Site Manager console ID or a local address.")
        console = Console(
            origin="https://api.ui.com", console_id=body.console_id, key_file="/dev/null"
        )
    console._setup_key = body.api_key
    current = None
    linked = []
    try:
        if body.replace_id:
            current = next(
                (
                    b
                    for b in await configured(tenant_id)
                    if b.id == body.replace_id and b.tenant_id == tenant_id and b._encrypted_key
                ),
                None,
            )
            if not current or body.site_id not in (None, current.site_id):
                raise HTTPException(409, "Select the original managed site.")
        sites = await list_sites(console)
        files = await asyncio.to_thread(bindings, settings.TOD_INTEGRATIONS_FILE, None)
        if current:
            linked = await check_links(console, current, sites)
            sites = [s for s in sites if s.id == current.site_id]
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None
    if body.site_id is None:
        return {"sites": sites, "linked": linked}
    site = next((s for s in sites if s.id == body.site_id), None)
    if not site:
        raise HTTPException(400, "Choose a site visible to this key.")
    if any(
        b.site_id == site.id
        and (
            b.tenant_id == tenant_id
            or (b.console_id == console.console_id and b.origin == console.origin)
        )
        for b in files
    ):
        raise HTTPException(409, "This site is already configured on the server.")
    params = dict(
        tenant=tenant_id,
        console=body.console_id,
        site=site.id,
        ip=body.local_ip,
        tls=body.tls_name,
        pem=console._pem,
        key=await encrypt_credentials_transit(key, str(tenant_id)),
    )
    try:
        async with AdminAsyncSessionLocal.begin() as db:
            if current:
                params["id"] = current.id
                if not await db.scalar(
                    text("SELECT 1 FROM unifi_sites WHERE id=:id AND tenant_id=:tenant FOR UPDATE"),
                    params,
                ):
                    raise HTTPException(409, "Site no longer configured.")
                uid = await db.scalar(
                    text("""UPDATE unifi_sites SET console_id=:console,
                    local_ip=:ip,tls_name=:tls,ca_pem=:pem,encrypted_key=:key
                    WHERE id=:id AND tenant_id=:tenant AND site_id=:site RETURNING id"""),
                    params,
                )
                pairs = await db.execute(
                    text("""SELECT unifi_source_id,id FROM devices
                    WHERE unifi_site_id=:id AND tenant_id=:tenant FOR UPDATE"""),
                    params,
                )
                if dict(pairs.all()) != current.snmp_links:
                    raise HTTPException(409, "Device links changed. Test the connection again.")
            else:
                await db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext(:scope))"),
                    dict(scope=str(tenant_id)),
                )
                if await db.scalar(
                    text("SELECT 1 FROM unifi_sites WHERE site_id=:site AND tenant_id=:tenant"),
                    params,
                ):
                    raise HTTPException(409, "Site already connected. Use Change connection.")
                uid = await db.scalar(
                    text("""INSERT INTO unifi_sites
                    (tenant_id,console_id,site_id,label,encrypted_key,local_ip,tls_name,ca_pem)
                    VALUES (:tenant,:console,:site,:label,:key,:ip,:tls,:pem) RETURNING id"""),
                    dict(**params, label=site.name.strip()[:100] or str(site.id)),
                )
            await log_action(
                db,
                tenant_id,
                actor,
                "unifi_connection_updated" if current else "unifi_connected",
                resource_type="unifi_site",
                resource_id=str(uid),
                transactional=True,
            )
    except IntegrityError:
        raise HTTPException(409, "Site already configured or organization unavailable.") from None
    return {"id": uid}


@router.delete("/unifi/{integration_id}")
async def disconnect(
    tenant_id: UUID, integration_id: UUID, user: CurrentUser = Depends(require_super_admin)
):
    async with AdminAsyncSessionLocal.begin() as db:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": str(tenant_id)}
        )
        await db.execute(
            text("""UPDATE devices SET unifi_site_id=NULL, unifi_source_id=NULL,
            status='unknown' WHERE tenant_id=:tenant AND unifi_site_id=:id
            AND encrypted_credentials_transit IS NULL AND encrypted_credentials IS NULL
            AND credential_profile_id IS NULL"""),
            dict(tenant=tenant_id, id=integration_id),
        )
        if await db.scalar(
            text("""SELECT 1 FROM devices WHERE tenant_id=:tenant
            AND unifi_site_id=:id AND (encrypted_credentials_transit IS NOT NULL
            OR encrypted_credentials IS NOT NULL OR credential_profile_id IS NOT NULL) LIMIT 1"""),
            dict(tenant=tenant_id, id=integration_id),
        ):
            raise HTTPException(409, "Turn off SNMP port polling before disconnecting.")
        removed = await db.scalar(
            text("""DELETE FROM unifi_sites
            WHERE tenant_id=:tenant AND id=:id RETURNING id"""),
            dict(tenant=tenant_id, id=integration_id),
        )
        if not removed:
            raise HTTPException(404, "Site not found.")
        await log_action(
            db,
            tenant_id,
            user.user_id,
            "unifi_disconnected",
            resource_type="unifi_site",
            resource_id=str(integration_id),
            transactional=True,
        )
    return {"removed": True}


@router.get("/{integration_id}/ports", dependencies=[Depends(require_super_admin)])
async def port_options(
    tenant_id: UUID, adapter: UniFi = Depends(provider), db: AsyncSession = Depends(get_db)
):
    b = adapter.binding
    await set_tenant_context(db, str(tenant_id))
    linked = (
        (
            await db.execute(
                text("""SELECT d.id,d.hostname,d.ip_address,
        (SELECT count(*) FROM jsonb_object_keys(p.profile_data->'supplemental_ports')) AS count,
        d.encrypted_credentials_transit IS NOT NULL AS enabled
        FROM devices d JOIN snmp_profiles p ON d.snmp_profile_id=p.id AND p.tenant_id=d.tenant_id
        WHERE d.tenant_id=:t AND d.id=ANY(CAST(:ids AS uuid[]))
        AND p.profile_data ? 'supplemental_ports'"""),
                dict(t=tenant_id, ids=list(b.snmp_links.values())),
            )
        )
        .mappings()
        .all()
    )
    assigned = {row["id"]: row for row in linked}
    output = [
        dict(source_id=k, name=assigned[v]["hostname"], **assigned[v])
        for k, v in b.snmp_links.items()
        if v in assigned
    ]
    if b._encrypted_key is None:
        return output
    try:
        for router in await inventory_devices(adapter):
            if b.snmp_links.get(UUID(router.identity.source_id)) not in assigned:
                output.append(
                    dict(
                        source_id=router.identity.source_id,
                        name=router.name,
                        enabled=False,
                        id=b.snmp_links.get(UUID(router.identity.source_id)),
                    )
                )
    except IntegrationError as exc:
        if not output:
            raise HTTPException(502, str(exc)) from None
    return output


@router.post("/{integration_id}/ports")
@limiter.limit("10/minute")
async def enable_ports(
    request: Request,
    tenant_id: UUID,
    data: PortSetup,
    user: CurrentUser = Depends(require_super_admin),
    adapter: UniFi = Depends(provider),
    db: AsyncSession = Depends(get_db),
):
    if adapter.binding._encrypted_key is None:
        raise HTTPException(409, "This site is managed on the server.")
    await set_tenant_context(db, str(tenant_id))
    try:
        uid = await enroll(db, adapter, data)
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None
    except IntegrityError:
        raise HTTPException(
            409, "Device or SNMP collection template already exists. Check the inventory."
        ) from None
    await log_action(
        db, tenant_id, user.user_id, "unifi_ports_enabled", device_id=uid, transactional=True
    )
    return {"id": uid}


@router.delete("/{integration_id}/ports/{source_id}")
async def disable_ports(
    tenant_id: UUID,
    integration_id: UUID,
    source_id: UUID,
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    await set_tenant_context(db, str(tenant_id))
    uid = await db.scalar(
        text("""UPDATE devices d SET encrypted_credentials_transit=NULL, snmp_version=NULL
        FROM snmp_profiles p WHERE d.tenant_id=:t AND d.unifi_site_id=:site AND d.unifi_source_id=:source
        AND d.snmp_profile_id=p.id AND p.tenant_id=d.tenant_id AND p.profile_data ? 'supplemental_ports'
        AND d.device_type='snmp' AND d.credential_profile_id IS NULL AND d.encrypted_credentials IS NULL
        RETURNING d.id"""),
        dict(t=tenant_id, site=integration_id, source=source_id),
    )
    if not uid:
        raise HTTPException(404, "No wizard-managed SNMP collection template found.")
    await log_action(
        db, tenant_id, user.user_id, "unifi_ports_disabled", device_id=uid, transactional=True
    )
    return {"disabled": True}


class LinkSelection(BaseModel):
    source_ids: list[UUID] = Field(min_length=1, max_length=25)


@router.post("/{integration_id}/link")
@limiter.limit("10/minute")
async def link_devices(
    request: Request,
    tenant_id: UUID,
    selection: LinkSelection,
    user: CurrentUser = Depends(require_super_admin),
    adapter: UniFi = Depends(provider),
    db: AsyncSession = Depends(get_db),
):
    if adapter.binding._encrypted_key is None:
        raise HTTPException(409, "This site is managed on the server.")
    try:
        devices = await inventory_devices(adapter)
        by_id = {d.identity.source_id: d for d in devices}
        if len(by_id) != len(devices):
            raise HTTPException(409, "Inventory changed. Refresh and try again.")
        await set_tenant_context(db, str(tenant_id))
        linked = {}
        for source in selection.source_ids:
            uid = await add_controller_device(db, adapter, source, by_id.get(str(source)))
            await log_action(
                db,
                tenant_id,
                user.user_id,
                "unifi_device_linked",
                device_id=uid,
                transactional=True,
            )
            linked[str(source)] = uid
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None
    except IntegrityError:
        raise HTTPException(
            409, "Device or hostname already exists. No devices were added."
        ) from None
    return {"linked": linked}


@router.post("/{integration_id}/ports/discover", dependencies=[Depends(require_super_admin)])
@limiter.limit("10/minute")
async def discover_ports(
    request: Request,
    tenant_id: UUID,
    data: PortSetup,
    adapter: UniFi = Depends(provider),
    db: AsyncSession = Depends(get_db),
):
    if adapter.binding._encrypted_key is None:
        raise HTTPException(409, "This site is managed on the server.")
    await set_tenant_context(db, str(tenant_id))
    try:
        _, rows = await preview(db, adapter, data)
        return rows
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None


@router.post(
    "/{integration_id}/ports/{source_id}/inspect", dependencies=[Depends(require_super_admin)]
)
@limiter.limit("10/minute")
async def inspect_ports(
    request: Request,
    tenant_id: UUID,
    source_id: UUID,
    adapter: UniFi = Depends(provider),
    db: AsyncSession = Depends(get_db),
):
    return await saved_interfaces(db, tenant_id, adapter, source_id)


async def saved_interfaces(db, tenant_id, adapter, source_id):
    """Only probe the existing linked address using its own credential."""
    import json
    from app.services.crypto import decrypt_credentials_transit
    from app.services.interface_discovery import discover

    await set_tenant_context(db, str(tenant_id))
    device_id = adapter.binding.snmp_links.get(source_id)
    if not device_id:
        raise HTTPException(404, "No linked device.")
    device = (
        (
            await db.execute(
                text("""SELECT d.ip_address,d.snmp_port,d.encrypted_credentials_transit,
        p.profile_data->'interface_labels' AS labels, p.profile_data->'supplemental_ports' AS mapping FROM devices d
        JOIN snmp_profiles p ON p.id=d.snmp_profile_id AND p.tenant_id=d.tenant_id
        WHERE d.tenant_id=:t AND d.id=:id AND d.device_type='snmp' AND d.snmp_version='v2c'
        AND d.encrypted_credentials_transit IS NOT NULL"""),
                dict(t=tenant_id, id=device_id),
            )
        )
        .mappings()
        .first()
    )
    if not device or not isinstance(device["mapping"], dict):
        raise HTTPException(404, "No supplemental SNMP collection template.")
    saved = json.loads(
        await decrypt_credentials_transit(device["encrypted_credentials_transit"], str(tenant_id))
    )
    if saved.get("type") != "snmp_v2c" or not saved.get("community"):
        raise HTTPException(409, "Check SNMP credential type.")
    rows = await discover(
        db,
        tenant_id,
        device["ip_address"],
        snmp_port=device["snmp_port"],
        community=saved["community"],
    )
    for row in rows:
        row["selected"] = row["selectable"] and row["name"] in device["mapping"]
        row["label"] = (device["labels"] or {}).get(row["name"], "")
        row["port"] = device["mapping"].get(row["name"])
    return rows


class InterfaceEdit(BaseModel):
    interfaces: dict[str, str] = Field(min_length=1, max_length=1024)


@router.put("/{integration_id}/ports/{source_id}")
@limiter.limit("10/minute")
async def edit_interfaces(
    request: Request,
    tenant_id: UUID,
    source_id: UUID,
    data: InterfaceEdit,
    user: CurrentUser = Depends(require_super_admin),
    adapter: UniFi = Depends(provider),
    db: AsyncSession = Depends(get_db),
):
    import json
    from app.services.interface_discovery import selection

    b = adapter.binding
    uid = b.snmp_links.get(source_id)
    if not uid or b._encrypted_key is None:
        raise HTTPException(409, "Select a wizard-managed device.")
    await set_tenant_context(db, str(tenant_id))
    params = dict(t=tenant_id, site=b.id, source=source_id, id=uid)
    profile = await db.scalar(
        text("""SELECT p.id FROM devices d JOIN snmp_profiles p ON p.id=d.snmp_profile_id
      AND p.tenant_id=d.tenant_id WHERE d.tenant_id=:t AND d.unifi_site_id=:site AND d.unifi_source_id=:source
      AND d.id=:id AND NOT EXISTS (SELECT 1 FROM devices o WHERE o.snmp_profile_id=p.id AND o.id<>d.id)
      FOR UPDATE OF d,p"""),
        params,
    )
    if not profile:
        raise HTTPException(409, "A dedicated SNMP collection template is required.")
    rows = await saved_interfaces(db, tenant_id, adapter, source_id)
    mapping, labels = selection(rows, data.interfaces)
    for row in rows:
        if row["name"] in mapping:
            mapping[row["name"]] = row.get("port") or 0
    await db.execute(
        text("""UPDATE snmp_profiles SET profile_data=profile_data || CAST(:patch AS jsonb),
          updated_at=now() WHERE tenant_id=:t AND id=:profile"""),
        dict(
            t=tenant_id,
            profile=profile,
            patch=json.dumps(dict(supplemental_ports=mapping, interface_labels=labels)),
        ),
    )
    await log_action(
        db, tenant_id, user.user_id, "unifi_interfaces_updated", device_id=uid, transactional=True
    )
    return {"id": uid}


def linked_device(device_id: UUID, entries: list[Binding] = Depends(sources)):
    for entry in entries:
        for source, uid in entry.snmp_links.items():
            if uid == device_id:
                return UniFi(entry), source
    raise HTTPException(404, "No configuration provider is linked to this device.")


@router.get("/configuration/{device_id}")
async def configuration(
    user: CurrentUser = Depends(require_tenant_admin_or_above), link=Depends(linked_device)
):
    adapter, source = link
    try:
        _, details = await adapter.details(str(source))
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None

    async def summary(path):
        try:
            items = await config.collection(adapter, path)
            return [
                dict(id=UUID(i["id"]), name=i["name"], enabled=i["enabled"], vlan=i.get("vlanId"))
                for i in items
            ]
        except (HTTPException, ValueError, TypeError, KeyError):
            return None

    networks, wifi = await asyncio.gather(summary("networks"), summary("wifi/broadcasts"))
    return dict(
        provider="UniFi",
        site=adapter.binding.label,
        interfaces=details,
        networks=networks,
        wifi=wifi,
        writable=user.is_super_admin and adapter.binding._encrypted_key is not None,
    )


@router.get(
    "/configuration/{device_id}/networks/{network_id}", dependencies=[Depends(require_super_admin)]
)
async def network_edit(network_id: UUID, link=Depends(linked_device)):
    adapter, _ = link
    data = await config.network(adapter, network_id)
    return dict(
        name=data["name"],
        revision=config.revision(data),
        editable=config.editable(data) and adapter.binding._encrypted_key is not None,
    )


class NetworkName(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    revision: str = Field(pattern="^[a-f0-9]{64}$")


@router.put("/configuration/{device_id}/networks/{network_id}")
@limiter.limit("5/minute")
async def rename_network(
    request: Request,
    tenant_id: UUID,
    device_id: UUID,
    network_id: UUID,
    body: NetworkName,
    link=Depends(linked_device),
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    adapter, _ = link
    if adapter.binding._encrypted_key is None:
        raise HTTPException(409, "Read-only site.")
    if not body.name.isprintable() or body.name.strip() != body.name:
        raise HTTPException(422, "Check the network name.")
    await set_tenant_context(db, str(tenant_id))
    await log_action(
        db,
        tenant_id,
        user.user_id,
        "unifi_network_rename_requested",
        resource_type="network",
        resource_id=str(network_id),
        device_id=device_id,
    )
    await config.rename(adapter, network_id, body.name, body.revision)
    await set_tenant_context(db, str(tenant_id))
    await log_action(
        db,
        tenant_id,
        user.user_id,
        "unifi_network_renamed",
        resource_type="network",
        resource_id=str(network_id),
        device_id=device_id,
    )
    return {"verified": True}


def site_section(section: str):
    if section not in config.PATHS:
        raise HTTPException(404, "Unsupported configuration section.")
    return section


@router.get("/configuration/{device_id}/settings/{section}")
async def site_items(kind: str = Depends(site_section), link=Depends(linked_device)):
    adapter, _ = link
    items = await config.collection(adapter, config.PATHS[kind])
    return [
        dict(
            id=UUID(i["id"]),
            name=i.get("name") or i.get("domain") or i.get("type") or str(i["id"]),
            enabled=i.get("enabled"),
            type=i.get("type"),
            vlan=i.get("vlanId"),
            system=(i.get("metadata") or {}).get("origin") != "USER_DEFINED",
        )
        for i in items
    ]


@router.get("/configuration/{device_id}/settings/{section}/{uid}")
async def site_settings(
    uid: UUID,
    kind: str = Depends(site_section),
    link=Depends(linked_device),
    user: CurrentUser = Depends(require_tenant_admin_or_above),
):
    adapter, _ = link
    data = await config.resource(adapter, kind, uid)
    allowed = (
        user.is_super_admin
        and adapter.binding._encrypted_key is not None
        and config.can_edit(kind, data)
    )
    return dict(
        values={**config.controls(kind, data), **operations.extra(kind, data)},
        cloneable=bool(
            allowed and kind == "wifi" and data["securityConfiguration"]["type"] != "OPEN"
        ),
        deletable=bool(
            allowed and not data.get("enabled") and not (kind == "zones" and data.get("networkIds"))
        ),
        action=data.get("action", {}).get("type") if kind == "firewall" else None,
        revision=config.token(kind, data) if allowed else None,
    )


class SiteChanges(BaseModel):
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    changes: dict[str, bool | int | str] = Field(min_length=1, max_length=24)
    model_config = {"strict": True, "extra": "forbid"}


@router.put("/configuration/{device_id}/settings/{section}/{uid}")
@limiter.limit("5/minute")
async def update_site_settings(
    request: Request,
    tenant_id: UUID,
    device_id: UUID,
    uid: UUID,
    body: SiteChanges,
    kind: str = Depends(site_section),
    link=Depends(linked_device),
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    adapter, _ = link
    if adapter.binding._encrypted_key is None:
        raise HTTPException(409, "Read-only site.")
    await set_tenant_context(db, str(tenant_id))
    if not await db.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
        dict(key=f"unifi:{adapter.binding.id}"),
    ):
        raise HTTPException(409, "Another edit is in progress.")

    async def audit(outcome):
        await log_action(
            db,
            tenant_id,
            user.user_id,
            "unifi_settings_" + outcome,
            resource_type=kind,
            resource_id=str(uid),
            device_id=device_id,
            details={"fields": sorted(set(body.changes) & set(config.CONTROLS[kind].split()))},
        )

    await audit("requested")
    try:
        await config.apply_changes(adapter, kind, uid, body.changes, body.revision)
    except HTTPException:
        await audit("unverified")
        raise
    await audit("verified")
    return {"verified": True}


class CreateSettings(BaseModel):
    values: dict[str, int | str] = Field(min_length=1, max_length=10)
    model_config = {"strict": True, "extra": "forbid"}


class DeleteSettings(BaseModel):
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    confirm: UUID
    model_config = {"extra": "forbid"}


async def lifecycle(db, adapter, user, tenant_id, device_id, kind, body, uid=None):
    if adapter.binding._encrypted_key is None:
        raise HTTPException(409, "Read-only site.")
    await set_tenant_context(db, str(tenant_id))
    if not await db.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
        dict(key=f"unifi:{adapter.binding.id}"),
    ):
        raise HTTPException(409, "Another edit is in progress.")
    verb = "delete" if uid else "create"

    async def audit(state):
        await log_action(
            db,
            tenant_id,
            user.user_id,
            f"unifi_{verb}_{state}",
            resource_type=kind,
            resource_id=str(uid or adapter.binding.id),
            device_id=device_id,
        )

    await audit("requested")
    try:
        if uid:
            await operations.remove_item(adapter, kind, uid, body.revision)
        else:
            uid = await operations.create_item(adapter, kind, body.values)
    except HTTPException:
        await audit("unverified")
        raise
    await audit("verified")
    return {"verified": True, "id": uid}


@router.post("/configuration/{device_id}/settings/{section}", status_code=201)
@limiter.limit("5/minute")
async def create_setting(
    request: Request,
    tenant_id: UUID,
    device_id: UUID,
    body: CreateSettings,
    kind: str = Depends(site_section),
    link=Depends(linked_device),
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    return await lifecycle(db, link[0], user, tenant_id, device_id, kind, body)


@router.delete("/configuration/{device_id}/settings/{section}/{uid}")
@limiter.limit("5/minute")
async def delete_setting(
    request: Request,
    tenant_id: UUID,
    device_id: UUID,
    uid: UUID,
    body: DeleteSettings,
    kind: str = Depends(site_section),
    link=Depends(linked_device),
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    if body.confirm != uid:
        raise HTTPException(422, "Confirm the selected item.")
    return await lifecycle(db, link[0], user, tenant_id, device_id, kind, body, uid)


@router.get("/health")
async def integration_health(
    tenant_id: UUID,
    pve=Depends(clusters),
    entries: list[Binding] = Depends(sources),
    db: AsyncSession = Depends(get_db),
):
    from app.integrations.sdk import capabilities

    await set_tenant_context(db, str(tenant_id))
    linked = [uid for b in entries for uid in b.snmp_links.values()]
    stats = await db.execute(
        text("""SELECT device_type,count(*) AS count,max(last_seen) AS last_sync,
        count(*) FILTER(WHERE status<>'online' OR last_seen IS NULL OR last_seen<now()-interval '10 minutes') AS gaps
        FROM (
          SELECT d.device_type,d.status,CASE WHEN d.id=ANY(CAST(:linked AS uuid[])) THEN
            (SELECT max(time) FROM interface_metrics i WHERE i.tenant_id=:t AND i.device_id=d.id
               AND i.time>now()-interval '24 hours' AND i.interface<>'UniFi uplink' AND i.interface NOT LIKE 'Remote %')
            ELSE d.last_seen END AS last_seen
          FROM devices d
          WHERE d.tenant_id=:t AND (NOT (d.id=ANY(CAST(:linked AS uuid[]))) OR EXISTS
          (SELECT 1 FROM snmp_profiles p WHERE p.id=d.snmp_profile_id AND p.tenant_id=:t
          AND p.profile_data->'supplemental_ports'<>'{}'::jsonb))
        ) active GROUP BY device_type"""),
        dict(t=tenant_id, linked=linked),
    )
    groups = {r.device_type: r for r in stats}
    cards = []
    for provider, label in (("routeros", "RouterOS"), ("snmp", "SNMP")):
        row = groups.get(provider)
        cards.append(
            dict(
                id=provider,
                label=label,
                provider=provider,
                count=row._mapping["count"] if row else 0,
                last_sync=row.last_sync if row else None,
                gaps=row.gaps if row else 0,
                capabilities=capabilities(provider),
            )
        )
    for b in [*entries, *pve]:
        kind = "proxmox" if isinstance(b, proxmox.Cluster) else "unifi"
        health = (
            await db.execute(
                text("""SELECT observed_at,payload, max(observed_at) FILTER(WHERE NOT payload ? 'error') OVER() AS success FROM integration_observations
          WHERE tenant_id=:t AND provider=:kind AND integration_id=:id AND site_id=:site AND subject='health'
          ORDER BY observed_at DESC LIMIT 1"""),
                dict(t=tenant_id, id=b.id, site=b.site_id, kind=kind),
            )
        ).first()
        status = health.payload if health else {}
        cards.append(
            dict(
                id=b.id,
                label=b.label,
                provider=kind,
                managed=kind == "proxmox" and b._encrypted is not None,
                mode="Proxmox VE"
                if kind == "proxmox"
                else "Cloud Connector"
                if b.console_id
                else "Local Network",
                count=status.get("count"),
                gaps=status.get("partial"),
                last_sync=health.success if health else None,
                error=status.get("error"),
                monitor=b.monitor,
                capabilities=capabilities(kind),
            )
        )
    return cards


class PveSetup(BaseModel):
    replace_id: UUID | None = None
    label: str = Field(min_length=1, max_length=100)
    origin: str = Field(max_length=2048)
    token: SecretStr
    ca_pem: str = Field(default="", max_length=65536)
    save: bool = False


async def pve_inventory(b):
    from app.integrations.observations import read, scope
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal.begin() as db:
        previous = {r["subject"]: r for r in await read(db, scope(b))}
    try:
        async with asyncio.timeout(45):
            return await proxmox.snapshot(proxmox.Proxmox(b), previous)
    except (IntegrationError, TimeoutError) as e:
        raise HTTPException(502, str(e) or "Proxmox timed out.") from None


@router.post("/proxmox/setup")
@limiter.limit("10/minute")
async def setup_pve(
    request: Request,
    tenant_id: UUID,
    body: PveSetup,
    user: CurrentUser = Depends(require_super_admin),
):
    from uuid import uuid4
    from app.integrations.observations import scope, save
    from app.database import AsyncSessionLocal
    from datetime import UTC, datetime

    pem = public_pem(body.ca_pem)
    token = body.token.get_secret_value().strip()
    if not re.fullmatch(r"[^\s!=@]+@[^\s!=@]+![^\s!=]+=[^\s]+", token) or len(token) > 4096:
        raise HTTPException(422, "Use USER@REALM!TOKENID=VALUE.")
    try:
        b = proxmox.Cluster(
            id=body.replace_id or uuid4(),
            tenant_id=tenant_id,
            label=body.label.strip(),
            origin=body.origin.strip(),
            token_file="/dev/null",
        )
    except ValueError:
        raise HTTPException(
            422, "Use a label and HTTPS origin without credentials or an API path."
        ) from None
    b._preview = SecretStr(token)
    b._pem = pem
    existing = await proxmox.configured(None)
    if body.replace_id:
        if not any(
            item.id == b.id
            and item.tenant_id == tenant_id
            and item._encrypted
            and item.origin == b.origin
            for item in existing
        ):
            raise HTTPException(
                409, "Enter the original cluster HTTPS origin to replace its token."
            )
    elif any(item.origin == b.origin for item in existing):
        raise HTTPException(409, "Cluster already configured. Use Manage fleet.")
    at = datetime.now(UTC)
    rows = await pve_inventory(b)
    if not body.save:
        return {
            "resources": [
                {k: rows[s][k] for k in ("name", "resource_id", "source_state")}
                for s in rows["inventory"]["ids"]
            ]
        }
    encrypted = await encrypt_credentials_transit(token, str(tenant_id))
    try:
        async with AdminAsyncSessionLocal.begin() as db:
            if body.replace_id:
                if not await db.scalar(
                    text(
                        """DELETE FROM proxmox_sites WHERE tenant_id=:tenant AND id=:id AND origin=:origin RETURNING id"""
                    ),
                    dict(tenant=tenant_id, id=b.id, origin=str(b.origin)),
                ):
                    raise HTTPException(409, "Cluster no longer configured.")
            await db.execute(
                text("""INSERT INTO proxmox_sites(id,tenant_id,label,origin,encrypted_key,ca_pem)
            VALUES (:id,:tenant,:label,:origin,:key,:pem)"""),
                dict(
                    id=b.id,
                    tenant=tenant_id,
                    label=b.label,
                    origin=str(b.origin),
                    key=encrypted,
                    pem=pem,
                ),
            )
    except IntegrityError:
        raise HTTPException(
            409, "Cluster already configured or organization unavailable."
        ) from None
    async with AsyncSessionLocal.begin() as db:
        await save(db, scope(b), at, rows)
        await log_action(db, tenant_id, user.user_id, "proxmox_connect", "integration", str(b.id))
    return {"id": b.id}


@router.delete("/proxmox/{integration_id}")
async def disconnect_pve(
    tenant_id: UUID, integration_id: UUID, user: CurrentUser = Depends(require_super_admin)
):
    async with AdminAsyncSessionLocal.begin() as db:
        params = dict(tenant=tenant_id, id=integration_id)
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), dict(scope=str(tenant_id))
        )
        if await db.scalar(
            text("SELECT 1 FROM devices WHERE tenant_id=:tenant AND proxmox_id=:id LIMIT 1"), params
        ):
            raise HTTPException(409, "Remove enrolled devices from the fleet before disconnecting.")
        if not await db.scalar(
            text("DELETE FROM proxmox_sites WHERE tenant_id=:tenant AND id=:id RETURNING id"),
            params,
        ):
            raise HTTPException(404, "Wizard connection not found.")
        await log_action(
            db, tenant_id, user.user_id, "proxmox_disconnect", "integration", str(integration_id)
        )
    return {"disconnected": True}


class FleetChoice(BaseModel):
    selected: set[UUID] = Field(max_length=5000)
    alerts: set[UUID] = Field(max_length=5000)


@router.post("/proxmox/{integration_id}/fleet")
async def pve_fleet(
    tenant_id: UUID,
    integration_id: UUID,
    body: FleetChoice | None = None,
    user: CurrentUser = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    from datetime import UTC, datetime

    b = next(
        (x for x in await proxmox.configured(tenant_id) if x.id == integration_id and x.monitor),
        None,
    )
    if not b:
        raise HTTPException(404, "Monitored cluster unavailable.")
    at = datetime.now(UTC)
    rows = await pve_inventory(b)
    if body is None:
        linked = await proxmox.links(db, b)
        return [
            dict(
                id=s,
                name=rows[s]["name"],
                resource=rows[s]["resource_id"],
                state=rows[s]["source_state"],
                guest=rows[s]["kind"] != "node",
                linked=s in linked,
                alerts=bool(s in linked and linked[s].proxmox_alerts),
            )
            for s in rows["inventory"]["ids"]
            if rows[s]["kind"] != "storage"
        ]
    try:
        added, events = await proxmox.enroll(
            db, b, rows, set(map(str, body.selected)), set(map(str, body.alerts)), at
        )
    except IntegrationError as exc:
        raise HTTPException(409, str(exc)) from None
    await log_action(
        db,
        tenant_id,
        user.user_id,
        "proxmox_fleet",
        "integration",
        str(b.id),
        details={"added": added, "alerts": len(body.alerts)},
        transactional=True,
    )
    if events:
        await db.commit()
        await proxmox.notify_guests(tenant_id, events)
    return {"added": added}


@router.get("/proxmox/device/{device_id}")
async def pve_device(
    tenant_id: UUID,
    device_id: UUID,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    from app.integrations.observations import read

    if not user.is_super_admin and user.tenant_id != tenant_id:
        raise HTTPException(403, "Access denied")
    await set_tenant_context(db, str(tenant_id))
    row = (
        await db.execute(
            text("""SELECT proxmox_id,proxmox_source_id FROM devices
        WHERE id=:id AND tenant_id=:tenant AND device_type='proxmox'"""),
            dict(id=device_id, tenant=tenant_id),
        )
    ).first()
    if not row:
        raise HTTPException(404, "Device not found.")
    return await read(
        db,
        dict(tenant=tenant_id, provider="proxmox", binding=row.proxmox_id, site=row.proxmox_id),
        str(row.proxmox_source_id),
        2016,
    )
