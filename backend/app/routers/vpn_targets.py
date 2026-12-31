"""An administrator explicitly selects each host before any network contact."""

from typing import Literal
from ipaddress import IPv4Address
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.middleware.rbac import require_human
from app.middleware.tenant_context import CurrentUser
from app.models.vpn import VpnPeer
from app.models.device import Device
from app.routers.vpn import _check_tenant_access, _can_disclose_peer_keys
from app.schemas.device import DeviceCreate
from app.services import vpn_service as vpn, snmp_proxy, device
from app.services.vpn_targets import (
    REVERSE,
    allocate,
    validate_target,
    plan,
    deploy,
    check_ssh,
    ping_check,
    tcp_check,
)
from app.services.interface_discovery import snmp_credentials
from app.services import device_probe
from app.services.audit_service import log_action
from app.config import settings


async def context(
    tenant_id: UUID,
    peer_id: UUID,
    user: CurrentUser = Depends(require_human),
    db: AsyncSession = Depends(get_db),
):
    await _check_tenant_access(user, tenant_id, db)
    if not _can_disclose_peer_keys(user):
        raise HTTPException(403, "Administrator required")
    config = await vpn.get_vpn_config(db, tenant_id)
    peer = await db.scalar(
        select(VpnPeer).where(VpnPeer.id == peer_id, VpnPeer.tenant_id == tenant_id)
    )
    if not config or not peer:
        raise HTTPException(404, "Peer unavailable")
    return config, peer


router = APIRouter(prefix="/tenants/{tenant_id}/vpn/peers/{peer_id}/targets", tags=["vpn"])


Service = Literal["ping", "snmp", "ssh", "routeros", "winbox", "logs", "flows"]


def require_collector(services):
    if not settings.TOD_COLLECTOR and REVERSE.keys() & set(services):
        raise HTTPException(409, "Enable the collector before configuring telemetry forwarding.")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    services: list[Service] = Field(min_length=1, max_length=7)


class Host(Selection):
    services: list[Service] = Field(
        default_factory=lambda: ["ping", "snmp"], min_length=1, max_length=7
    )
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128, pattern=r"^[^\p{Cc}\p{Cf}]+$")
    address: IPv4Address


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    community: SecretStr | None = Field(default=None, min_length=1, max_length=255)
    profile_id: UUID | None = None
    router_profile_id: UUID | None = None
    enroll: bool = False


def enabled(config, peer):
    if not config.is_enabled or not peer.is_enabled:
        raise HTTPException(409, "Enable the VPN peer first")


def display(config, row):
    return {**row, **plan(config, row, row["services"])}


@router.get("")
async def targets(ctx=Depends(context), db: AsyncSession = Depends(get_db)):
    config, peer = ctx
    rows = await db.execute(
        text("SELECT * FROM vpn_targets WHERE peer_id=:p ORDER BY name"), {"p": peer.id}
    )
    return [display(config, row) for row in rows.mappings()]


@router.post("")
async def reserve(data: Host, ctx=Depends(context), db: AsyncSession = Depends(get_db)):
    config, peer = ctx
    enabled(config, peer)
    require_collector(data.services)
    await device.require_allowed_address(db, config.tenant_id, str(data.address))
    await vpn.lock_allocation(db, config.tenant_id)
    existing = (
        (
            await db.execute(
                text("SELECT * FROM vpn_targets WHERE peer_id=:p AND address=:ip"),
                {"p": peer.id, "ip": str(data.address)},
            )
        )
        .mappings()
        .first()
    )
    if existing:
        if data.name != existing["name"]:
            raise HTTPException(409, "This gateway already has a mapping for that address")
        result = display(config, existing)
        await vpn._commit_and_sync(db)
        return result
    used = await vpn.used_addresses(db, config.tenant_id)
    try:
        target = validate_target(data.address)
        alias = allocate(config.subnet, used)
    except ValueError as e:
        raise HTTPException(422, str(e))
    row = (
        (
            await db.execute(
                text("""INSERT INTO vpn_targets(tenant_id,peer_id,name,address,alias,services)
        VALUES (:t,:p,:n,:a,:v,:s) RETURNING *"""),
                dict(
                    t=config.tenant_id,
                    p=peer.id,
                    n=data.name,
                    a=target,
                    v=alias,
                    s=list(dict.fromkeys(data.services)),
                ),
            )
        )
        .mappings()
        .one()
    )
    result = display(config, row)
    await vpn._commit_and_sync(db)
    return result


async def locked_target(db, config, peer, target_id):
    row = (
        (
            await db.execute(
                text(
                    "SELECT * FROM vpn_targets WHERE tenant_id=:t AND peer_id=:p AND id=:id FOR UPDATE"
                ),
                dict(t=config.tenant_id, p=peer.id, id=target_id),
            )
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "Unknown target")
    await device.require_allowed_address(db, config.tenant_id, row["alias"])
    return row


@router.post("/{target_id}/preview")
async def preview(
    target_id: UUID, data: Selection, ctx=Depends(context), db: AsyncSession = Depends(get_db)
):
    config, peer = ctx
    row = await locked_target(db, config, peer, target_id)
    require_collector(data.services)
    return plan(config, row, list(dict.fromkeys(data.services)))


@router.post("/{target_id}/rules/{action}")
async def rules(
    target_id: UUID,
    action: Literal["apply", "manual", "remove"],
    data: Selection,
    user: CurrentUser = Depends(require_human),
    ctx=Depends(context),
    db: AsyncSession = Depends(get_db),
):
    config, peer = ctx
    row = await locked_target(db, config, peer, target_id)
    services = list(dict.fromkeys(data.services))
    if action != "remove":
        require_collector(services)
        enabled(config, peer)
        await device.require_allowed_address(db, config.tenant_id, row["address"])
    if action == "manual":
        if row["managed"]:
            raise HTTPException(409, "Remove managed rules before switching to manual setup.")
        await db.execute(
            text("UPDATE vpn_targets SET services=:s WHERE id=:id AND tenant_id=:t"),
            dict(s=services, id=target_id, t=config.tenant_id),
        )
    elif action == "apply" or row["managed"]:
        await deploy(db, config, peer, row, services if action == "apply" else [])
    else:
        raise HTTPException(409, "Manual rules must be removed on the gateway.")
    await log_action(
        db,
        config.tenant_id,
        user.user_id,
        "vpn_rules_" + action,
        resource_type="vpn_target",
        resource_id=str(target_id),
        details={"services": services if action != "remove" else []},
        transactional=True,
    )
    await vpn.notify_collector(db)
    return {"managed": action == "apply"}


@router.post("/{target_id}/probe")
async def probe(
    target_id: UUID, data: Probe, ctx=Depends(context), db: AsyncSession = Depends(get_db)
):
    config, peer = ctx
    enabled(config, peer)
    row = await locked_target(db, config, peer, target_id)
    services = row["services"]
    alias = row["alias"]
    device_id = row["device_id"]
    target = (
        await db.scalar(
            select(Device).where(
                Device.id == device_id,
                Device.tenant_id == config.tenant_id,
                Device.ip_address == alias,
            )
        )
        if device_id
        else None
    )
    if device_id and not target:
        raise HTTPException(409, "Check the linked device address.")
    checks = {}
    result = {}
    enrollment = None
    if "ping" in services:
        result["ping"] = await ping_check(alias)
    if "snmp" in services:
        if data.profile_id:
            credentials = await snmp_credentials(db, config.tenant_id, data.profile_id)
        elif data.community:
            credentials = {"snmp_version": "v2c", "community": data.community.get_secret_value()}
        else:
            credentials = None
        if credentials:
            info = await snmp_proxy.snmp_discover(alias, **credentials)
            ok = not info.get("error") and bool(info.get("sys_object_id"))
            checks["snmp"] = "SNMP verified" if ok else "No verified SNMP response"
            if ok:
                result.update(sys_name=info.get("sys_name"), sys_object_id=info["sys_object_id"])
                enrollment = dict(
                    device_type="snmp",
                    snmp_version=credentials["snmp_version"],
                    credential_profile_id=data.profile_id,
                    community=None if data.profile_id else credentials["community"],
                )
        else:
            checks["snmp"] = "Choose an SNMP device credential or supply a community to test"
    if "routeros" in services:
        outcome = None
        if (
            target
            and target.device_type == "routeros"
            and target.tls_mode != "plain"
            and target.api_ssl_port == 8729
        ):
            outcome = await device_probe.probe_stored_device(str(device_id))
        elif data.router_profile_id and not target:
            profile = await device._require_credential_profile(
                db, config.tenant_id, data.router_profile_id
            )
            if profile.credential_type != "routeros":
                raise HTTPException(422, "Choose a RouterOS device credential.")
            creds = await device._decrypt_profile_credentials(db, config.tenant_id, profile.id)
            if not creds:
                raise HTTPException(422, "Check RouterOS credentials.")
            outcome = await device_probe.probe_new_device(alias, 8728, 8729, *creds)
            enrollment = (
                dict(device_type="routeros", credential_profile_id=profile.id)
                if outcome.ok
                else None
            )
        checks["routeros"] = (
            (
                "API login verified"
                if outcome.ok
                else "API login unverified · check TLS and credentials"
            )
            if outcome
            else await tcp_check(alias, 8729)
        )
    for key, port in (("winbox", 8291), ("ssh", 22)):
        if key in services:
            checks[key] = await tcp_check(alias, port)
    if (
        target
        and "ssh" in checks
        and target.ssh_port == 22
        and target.device_type == "routeros"
        and checks["ssh"].startswith("TCP reachable")
    ):
        await check_ssh(db, config.tenant_id, target, checks)
    if data.enroll and not device_id:
        if not enrollment:
            raise HTTPException(502, "Verify a polling credential before enrollment.")
        if await db.scalar(
            select(Device.id).where(
                Device.tenant_id == config.tenant_id,
                (Device.ip_address == row["alias"]) | (Device.hostname == row["name"]),
            )
        ):
            raise HTTPException(409, "Device name or alias already in use")
        gateway = await db.get(Device, peer.device_id)
        created = await device.create_device(
            db,
            config.tenant_id,
            DeviceCreate(
                hostname=row["name"],
                ip_address=row["alias"],
                **enrollment,
            ),
            settings.get_encryption_key_bytes(),
        )
        device_id = created.id
        await db.execute(
            text(
                "UPDATE devices SET upstream_id=:parent,site_id=:site WHERE id=:id AND tenant_id=:t"
            ),
            dict(parent=gateway.id, site=gateway.site_id, id=device_id, t=config.tenant_id),
        )
        await db.execute(
            text("UPDATE vpn_targets SET device_id=:d WHERE id=:id"),
            dict(d=device_id, id=target_id),
        )
    return dict(device_id=device_id, checks=checks, can_enroll=bool(enrollment), **result)


@router.delete("/{target_id}", status_code=204)
async def remove(target_id: UUID, ctx=Depends(context), db: AsyncSession = Depends(get_db)):
    config, peer = ctx
    row = await locked_target(db, config, peer, target_id)
    if row["device_id"]:
        raise HTTPException(409, "Remove the enrolled device first")
    if row["managed"]:
        await deploy(db, config, peer, row, [])
    deleted = await db.scalar(
        text(
            "DELETE FROM vpn_targets WHERE id=:id AND peer_id=:p AND device_id IS NULL RETURNING id"
        ),
        dict(id=target_id, p=peer.id),
    )
    if not deleted:
        raise HTTPException(409, "Remove the enrolled device first or refresh targets")
    await vpn._commit_and_sync(db)
