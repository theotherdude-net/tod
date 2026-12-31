"""Opt-in interface monitoring for Cloud Connector sites."""

import json
from ipaddress import IPv4Address, IPv4Network
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import text

from app.schemas.device import DeviceCreate
from app.services import device
from app.services.crypto import encrypt_credentials_transit
from app.config import settings

from app.services.interface_discovery import discover, selection
from app.integrations.sdk import IntegrationError


class PortSetup(BaseModel):
    interfaces: dict[str, str] = Field(default_factory=dict, max_length=1024)
    source_id: UUID
    address: IPv4Address
    community: SecretStr = Field(min_length=1, max_length=255)

    @field_validator("address")
    @classmethod
    def lan_only(cls, ip):
        if not any(
            ip in IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ):
            raise ValueError("Enter a private LAN address")
        return ip


async def inventory_devices(adapter):
    result = []
    offset = 0
    while True:
        page = await adapter.inventory(offset, 100)
        if page.total > 5000:
            raise HTTPException(400, "Site exceeds the supported inventory size.")
        result.extend(page.devices)
        if page.next_offset is None:
            return result
        offset = page.next_offset


async def add_controller_device(db, adapter, source, item):
    from app.models.device import Device

    b = adapter.binding
    if not item or not item.address:
        raise HTTPException(400, "The selected device must have a controller-reported IP address.")
    await device.require_allowed_address(db, b.tenant_id, item.address)
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": str(b.tenant_id)}
    )
    if await db.scalar(
        text("""SELECT 1 FROM devices WHERE tenant_id=:t
        AND (ip_address=:ip OR (unifi_site_id=:site AND unifi_source_id=:source))"""),
        dict(t=b.tenant_id, ip=item.address, site=b.id, source=source),
    ):
        raise HTTPException(
            409, "Device or address already in use. Existing monitoring was left unchanged."
        )
    row = Device(
        tenant_id=b.tenant_id,
        hostname=item.name[:255],
        ip_address=item.address,
        device_type="snmp",
        model=item.model,
        firmware_version=item.firmware,
        status="unknown",
    )
    db.add(row)
    await db.flush()
    await db.execute(
        text("""UPDATE devices SET unifi_site_id=:site,unifi_source_id=:source
        WHERE tenant_id=:t AND id=:id"""),
        dict(t=b.tenant_id, site=b.id, source=source, id=row.id),
    )
    return row.id


async def preview(db, adapter, data):
    sid = str(data.source_id)
    target = next(
        (d for d in await inventory_devices(adapter) if d.identity.source_id == sid), None
    )
    if not target:
        raise HTTPException(400, "Choose a device from the selected site.")
    rows = await discover(
        db,
        adapter.binding.tenant_id,
        str(data.address),
        community=data.community.get_secret_value(),
    )
    # This adapter knows one verified numbering convention. Other names stay unmapped.
    if target.model == "UDR7" and {f"eth{i}" for i in range(5)} <= {
        r["name"] for r in rows if r["unique"]
    }:
        try:
            _, details = await adapter.details(sid)
        except IntegrationError:
            details = None
        if details and sorted(p["idx"] for p in details["ports"]) == [1, 2, 3, 4, 5]:
            for row in rows:
                if row["name"] in ("eth0", "eth1", "eth2", "eth3", "eth4"):
                    row["port"] = int(row["name"][-1]) + 1
    return target, rows


async def enroll(db, adapter, data):
    b = adapter.binding
    sid = str(data.source_id)
    router, rows = await preview(db, adapter, data)
    mapping, labels = selection(rows, data.interfaces)
    for row in rows:
        if row["name"] in mapping:
            mapping[row["name"]] = row.get("port", 0)
    config = json.dumps(
        dict(version=1, supplemental_ports=mapping, interface_labels=labels, poll_groups={})
    )
    address = str(data.address)
    params = dict(t=b.tenant_id, site=b.id, source=data.source_id, ip=address)
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": str(b.tenant_id)}
    )
    existing = (
        (
            await db.execute(
                text("""SELECT id, unifi_site_id, unifi_source_id, snmp_profile_id,
        encrypted_credentials_transit IS NULL AND encrypted_credentials IS NULL
        AND credential_profile_id IS NULL AND device_type='snmp' AND (snmp_profile_id IS NULL OR EXISTS (
          SELECT 1 FROM snmp_profiles p WHERE p.tenant_id=:t AND p.id=devices.snmp_profile_id
          AND p.profile_data ? 'supplemental_ports' AND NOT EXISTS (SELECT 1 FROM devices other WHERE other.snmp_profile_id=p.id AND other.id<>devices.id))) AS reusable
        FROM devices WHERE tenant_id=:t AND
        (ip_address=:ip OR (unifi_site_id=:site AND unifi_source_id=:source)) FOR UPDATE"""),
                params,
            )
        )
        .mappings()
        .all()
    )
    if existing:
        row = existing[0]
        if (
            len(existing) != 1
            or not row["reusable"]
            or row["unifi_site_id"] != b.id
            or row["unifi_source_id"] != data.source_id
        ):
            raise HTTPException(
                409, "Device or address already in use. Existing monitoring was left unchanged."
            )
        profile = row["snmp_profile_id"]
        if profile:
            await db.execute(
                text(
                    "UPDATE snmp_profiles SET profile_data=CAST(:config AS jsonb),updated_at=now() WHERE tenant_id=:t AND id=:id"
                ),
                dict(config=config, t=b.tenant_id, id=profile),
            )
        else:
            profile = await create_profile(db, b.tenant_id, sid, config)
        encrypted = await encrypt_credentials_transit(
            json.dumps(dict(type="snmp_v2c", community=data.community.get_secret_value())),
            str(b.tenant_id),
        )
        await db.execute(
            text("""UPDATE devices SET ip_address=:ip, encrypted_credentials_transit=:key,
            snmp_profile_id=:profile,snmp_version='v2c',snmp_port=161 WHERE id=:id AND tenant_id=:t"""),
            dict(**params, profile=profile, key=encrypted, id=row["id"]),
        )
        return row["id"]
    profile = await create_profile(db, b.tenant_id, sid, config)
    result = await device.create_device(
        db,
        b.tenant_id,
        DeviceCreate(
            hostname=router.name[:255],
            ip_address=address,
            device_type="snmp",
            community=data.community.get_secret_value(),
            snmp_version="v2c",
            snmp_profile_id=profile,
        ),
        settings.get_encryption_key_bytes(),
    )
    await db.execute(
        text("""UPDATE devices SET unifi_site_id=:site,unifi_source_id=:source,
        model=:model WHERE tenant_id=:t AND id=:id"""),
        dict(**params, id=result.id, model=router.model),
    )
    return result.id


async def create_profile(db, tenant, sid, config):
    return await db.scalar(
        text("""INSERT INTO snmp_profiles
        (tenant_id,name,vendor,category,profile_data) VALUES
        (:t,:name,'Ubiquiti','network',CAST(:profile AS jsonb)) RETURNING id"""),
        dict(
            t=tenant,
            name="UniFi interfaces " + sid,
            profile=config,
        ),
    )
