"""Vendor-neutral IF-MIB discovery and stable selection by interface name."""

import json
import re
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services import snmp_proxy
from app.services.crypto import decrypt_credentials_hybrid


def classify(name, kind):
    n = name.casefold()
    if kind == 24 or re.fullmatch(r"lo\d*|loopback\d*", n):
        return "Loopback"
    if kind in (135, 136) or "." in n or n.startswith("vlan"):
        return "VLAN"
    if kind == 209 or re.match(r"br(\d|idge|[-_]|$)", n):
        return "Bridge"
    if kind == 71 or n.startswith(("wl", "wifi", "ath", "radio", "mld", "vwire", "wds", "cap")):
        return "Wireless"
    if kind == 161 or n.startswith(("bond", "lag", "port-channel", "ae")):
        return "Aggregate"
    if kind == 131 or n.startswith(
        ("wg", "gre", "tun", "tap", "erspan", "vxlan", "ipip", "eoip", "ppp", "sit")
    ):
        return "Tunnel"
    if n.startswith(("dummy", "switch", "veth", "docker", "ifb", "vir", "imq", "macvlan")):
        return "Virtual"
    if n.startswith(("sfp", "qsfp")):
        return "SFP"
    if kind in (6, 62, 117) or re.fullmatch(r"(eth(er)?|en[ops]|ge-|xe-|gi|te)\d[\w/-]*", n):
        return "Ethernet"
    return "Other"


async def discover(db, tenant, address, **credentials):
    from app.services.device import require_allowed_address

    await require_allowed_address(db, tenant, address)
    result = await snmp_proxy.snmp_discover(address, interfaces=True, **credentials)
    if result.get("error"):
        raise HTTPException(
            502, "No SNMP response. Check read access, address and poller reachability."
        )
    rows = result.get("interfaces") or []
    if not rows:
        raise HTTPException(422, "No named IF-MIB interfaces returned.")
    for row in rows:
        row["kind"] = classify(row["name"], row["if_type"])
        row["selectable"] = row["unique"] and row["bits"] in (32, 64)
        row["selected"] = row["selectable"] and row["kind"] in ("Ethernet", "SFP")
    return rows


def selection(rows, chosen):
    available = {r["name"] for r in rows if r["selectable"]}
    if not chosen or not set(chosen) <= available:
        raise HTTPException(409, "Select available interfaces. Rediscover if the device changed.")
    labels = {name: value.strip() for name, value in chosen.items() if value.strip()}
    if any(len(v) > 80 or not v.isprintable() for v in labels.values()):
        raise HTTPException(422, "Use printable labels up to 80 characters.")
    return {name: 0 for name in chosen}, labels


async def profile_discovery(db, tenant, address, profile_id, port=161):
    from app.services.device import require_allowed_address

    await require_allowed_address(db, tenant, address)
    return await discover(
        db, tenant, address, snmp_port=port, **await snmp_credentials(db, tenant, profile_id)
    )


async def snmp_credentials(db, tenant, profile_id):
    from app.services.device import _require_credential_profile

    profile = await _require_credential_profile(db, tenant, profile_id)
    version = {"snmp_v2c": "v2c", "snmp_v3": "v3"}.get(profile.credential_type)
    if not version:
        raise HTTPException(422, "Choose an SNMP v2c or v3 device credential.")
    cred = json.loads(
        await decrypt_credentials_hybrid(
            profile.encrypted_credentials_transit,
            profile.encrypted_credentials,
            str(tenant),
            settings.get_encryption_key_bytes(),
        )
    )
    keys = (
        "community",
        "username",
        "security_level",
        "auth_protocol",
        "auth_passphrase",
        "priv_protocol",
        "priv_passphrase",
    )
    return {"snmp_version": version, **{key: cred[key] for key in keys if key in cred}}


async def selected_profile(db, tenant, data):
    if (
        data.device_type != "snmp"
        or not data.credential_profile_id
        or data.snmp_profile_id
        or any(v is not None for v in (data.username, data.password, data.community))
        or not 1 <= data.snmp_port <= 65535
    ):
        raise HTTPException(422, "Selected interfaces require an SNMP device credential only.")
    rows = await profile_discovery(
        db, tenant, data.ip_address, data.credential_profile_id, data.snmp_port
    )
    names, labels = selection(rows, data.interface_selection)
    profile = await db.scalar(
        text("""SELECT profile_data FROM snmp_profiles
        WHERE tenant_id IS NULL AND is_system AND name='generic-snmp'""")
    )
    if not profile:
        raise HTTPException(503, "Generic SNMP collection template is missing.")
    profile["poll_groups"].pop("interfaces", None)
    profile.update(selected_interfaces=names, interface_labels=labels)
    return await db.scalar(
        text("""INSERT INTO snmp_profiles (tenant_id,name,profile_data)
        VALUES (:t,:name,CAST(:data AS jsonb)) RETURNING id"""),
        dict(
            t=tenant,
            name=f"Interfaces {data.ip_address} {str(uuid4())[:8]}",
            data=json.dumps(profile),
        ),
    )
