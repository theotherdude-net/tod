"""Device views and constrained, site-scoped network edits for UniFi Network v1."""

import hashlib
import json
from fastapi import HTTPException
from .unifi import _request, IntegrationError

# Unknown fields require review before a full replacement can be attempted.
FIELDS = set(
    """management name enabled vlanId dhcpGuarding cellularBackupEnabled
internetAccessEnabled ipv4Configuration ipv6Configuration isolationEnabled
mdnsForwardingEnabled zoneId""".split()
)


def revision(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def editable(data):
    meta = data.get("metadata") or {}
    return (
        meta.get("origin") == "USER_DEFINED"
        and meta.get("configurable", True) is True
        and data.get("default") is False
        and data.get("management") in {"GATEWAY", "SWITCH", "UNMANAGED"}
        and {"id", "name", "enabled", "vlanId"} <= data.keys()
        and data.keys() <= FIELDS | {"metadata", "id", "default"}
        and "****" not in json.dumps(data)
    )


async def site_request(adapter, path, **kwargs):
    try:
        return await _request(
            adapter.binding, f"/{adapter.binding.site_id}/{path}", adapter.transport, **kwargs
        )
    except IntegrationError as exc:
        raise HTTPException(502, str(exc)) from None


async def collection(adapter, path):
    items = []
    while len(items) < 1000:
        page = await site_request(adapter, path, offset=len(items), limit=100)
        batch = page.get("data")
        if not isinstance(batch, list) or page.get("offset") != len(items):
            break
        items.extend(batch)
        if len(items) == page.get("totalCount"):
            return items
        if not batch:
            break
    raise HTTPException(502, "Incomplete site inventory.")


async def network(adapter, uid):
    data = await site_request(adapter, f"networks/{uid}")
    if data.get("id") != str(uid):
        raise HTTPException(502, "Network identity mismatch.")
    return data


async def rename(adapter, uid, name, expected):
    current = await network(adapter, uid)
    if not editable(current) or revision(current) != expected:
        raise HTTPException(409, "Network changed or is read-only. Reload before editing.")
    body = {k: v for k, v in current.items() if k in FIELDS}
    body["name"] = name
    await site_request(adapter, f"networks/{uid}", network_update=body)
    updated = await network(adapter, uid)
    if any(updated.get(k) != v for k, v in body.items()):
        raise HTTPException(502, "Could not verify the saved settings. Check UniFi Network.")


# Only these resources can be addressed. Never forward arbitrary paths or JSON.
PATHS = {
    "networks": "networks",
    "wifi": "wifi/broadcasts",
    "dns": "dns/policies",
    "firewall": "firewall/policies",
    "zones": "firewall/zones",
    "acl": "acl-rules",
    "lists": "traffic-matching-lists",
}
WRITABLE = {
    "networks": FIELDS,
    "wifi": set(
        """type name enabled network securityConfiguration broadcastingDeviceFilter
 multicastToUnicastConversionEnabled clientIsolationEnabled hideName uapsdEnabled channel2gLockedTo6
 dtimPeriod2gLockedTo3 broadcastingFrequenciesGHz mloEnabled bandSteeringEnabled arpProxyEnabled
 bssTransitionEnabled advertiseDeviceName handoffSuggestionsConfiguration basicDataRateKbpsByFrequencyGHz
 blackoutScheduleConfiguration clientFilteringPolicy mdnsProxyConfiguration multicastFilteringPolicy""".split()
    ),
    "dns": set(
        "enabled type domain ipv4Address ipv6Address ttlSeconds mailServerDomain priority targetDomain".split()
    ),
    "firewall": set(
        "action connectionStateFilter description destination enabled ipProtocolScope ipsecFilter loggingEnabled name schedule source reportFlowEnabled".split()
    ),
    "zones": {"name", "networkIds"},
    "acl": set(
        "action description enabled enforcingDeviceFilter index name type destinationFilter sourceFilter protocolFilter".split()
    ),
    "lists": {"name", "type", "items"},
}
REQUIRED = {
    "networks": {"name", "enabled", "management", "vlanId"},
    "wifi": set(
        "type name enabled network securityConfiguration multicastToUnicastConversionEnabled clientIsolationEnabled hideName uapsdEnabled channel2gLockedTo6 dtimPeriod2gLockedTo3".split()
    ),
    "firewall": set(
        "action source destination enabled name ipProtocolScope loggingEnabled".split()
    ),
    "acl": {"type", "name", "action", "enabled", "index"},
    "zones": WRITABLE["zones"],
    "lists": WRITABLE["lists"],
}
DNS_FIELDS = {
    "A_RECORD": "ipv4Address",
    "AAAA_RECORD": "ipv6Address",
    "MX_RECORD": "mailServerDomain",
    "CNAME_RECORD": "targetDomain",
}
CONTROLS = {
    "networks": "name enabled vlanId isolationEnabled internetAccessEnabled mdnsForwardingEnabled cellularBackupEnabled ipv4Configuration.dhcpConfiguration.leaseTimeSeconds ipv4Configuration.dhcpConfiguration.domainName ipv4Configuration.dhcpConfiguration.pingConflictDetectionEnabled",
    "wifi": "name enabled hideName clientIsolationEnabled bandSteeringEnabled multicastToUnicastConversionEnabled uapsdEnabled arpProxyEnabled bssTransitionEnabled mloEnabled advertiseDeviceName channel2gLockedTo6 dtimPeriod2gLockedTo3",
    "dns": "domain enabled ipv4Address ipv6Address mailServerDomain targetDomain priority ttlSeconds",
    "firewall": "name description enabled loggingEnabled reportFlowEnabled",
    "zones": "name",
    "acl": "name description enabled",
    "lists": "name",
}
LIMITS = {
    "vlanId": (2, 4094),
    "priority": (0, 65535),
    "ttlSeconds": (1, 2147483647),
    "leaseTimeSeconds": (60, 31536000),
}


def can_edit(kind, d):
    meta = d.get("metadata") or {}
    if meta.get("origin") != "USER_DEFINED" or meta.get("configurable", True) is not True:
        return False
    extra = {"networks": {"default"}, "firewall": {"index"}}.get(kind, set())
    if d.keys() - WRITABLE[kind] - {"id", "metadata"} - extra or "****" in json.dumps(d):
        return False
    if kind == "dns":
        target = DNS_FIELDS.get(d.get("type"))
        return bool(
            target
            and {"domain", "enabled", target} <= d.keys()
            and (d["type"] != "MX_RECORD" or "priority" in d)
        )
    if not REQUIRED[kind] <= d.keys():
        return False
    if kind == "networks":
        return editable(d)
    if kind == "wifi":
        sec = d["securityConfiguration"]
        if not isinstance(sec, dict) or d["type"] not in {"STANDARD", "IOT_OPTIMIZED"}:
            return False
        if sec.get("type") == "OPEN":
            return sec.keys() == {"type"}
        key = sec.get("passphrase")
        return (
            sec.get("type")
            in {
                "WPA2_PERSONAL",
                "WPA3_PERSONAL",
                "WPA2_WPA3_PERSONAL",
                "WPA2_WPA3_PERSONAL_TRANSITION",
            }
            and isinstance(key, str)
            and 8 <= len(key) <= 64
            and len(set(key)) > 1
            and sec.keys()
            <= {
                "type",
                "passphrase",
                "pmfMode",
                "fastRoamingEnabled",
                "saeConfiguration",
                "wpa3FastRoamingEnabled",
            }
        )
    return True


def controls(kind, data):
    result = {}
    for path in CONTROLS[kind].split():
        value = data
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if type(value) in (bool, str, int):
            result[path] = value
    return result


def token(kind, data):
    import hmac
    from app.config import settings

    return hmac.digest(
        settings.JWT_SECRET_KEY.encode(),
        ("tod-unifi-edit/" + kind + "/" + revision(data)).encode(),
        "sha256",
    ).hex()


def validate_value(kind, path, old, value):
    import ipaddress
    import re

    field = path.split(".")[-1]
    if type(value) is not type(old):
        return False
    if type(value) is bool:
        return True
    if type(value) is int:
        bounds = LIMITS.get(field)
        return bounds and bounds[0] <= value <= bounds[1]
    if not value.isprintable() or value != value.strip():
        return False
    if field == "name":
        return bool(value) and len(value.encode()) <= (32 if kind == "wifi" else 64)
    if field == "description":
        return len(value) <= 255
    if field in ("ipv4Address", "ipv6Address"):
        try:
            return "%" not in value and ipaddress.ip_address(value).version == (
                4 if field == "ipv4Address" else 6
            )
        except ValueError:
            return False
    return len(value) <= 253 and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in value.split(".")
    )


async def resource(adapter, kind, uid):
    d = await site_request(adapter, f"{PATHS[kind]}/{uid}")
    if d.get("id") != str(uid):
        raise HTTPException(502, "Resource identity mismatch.")
    return d


async def apply_changes(adapter, kind, uid, changes, expected):
    from copy import deepcopy

    data = await resource(adapter, kind, uid)
    if not can_edit(kind, data) or token(kind, data) != expected:
        raise HTTPException(409, "Settings changed or are read-only. Reload before editing.")
    from .site_operations import extra, change

    special = extra(kind, data)
    before = controls(kind, data)
    body = deepcopy({k: v for k, v in data.items() if k in WRITABLE[kind]})
    if not changes:
        raise HTTPException(422, "Choose a setting.")
    for path, value in changes.items():
        if path in special:
            await change(adapter, body, path, value)
            continue
        if path not in before or not validate_value(kind, path, before[path], value):
            raise HTTPException(422, "Unsupported field or invalid value.")
        parts = path.split(".")
        obj = body
        for part in parts[:-1]:
            obj = obj[part]
        obj[parts[-1]] = value
    await site_request(adapter, f"{PATHS[kind]}/{uid}", network_update=body)
    updated = await resource(adapter, kind, uid)
    if any(
        key in special and extra(kind, updated).get(key) != extra(kind, body).get(key)
        for key in changes
    ) or any(k not in updated or updated[k] != v for k, v in body.items()):
        raise HTTPException(502, "Could not verify all saved settings. Check UniFi Network.")
