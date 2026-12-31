"""Translate user choices to UniFi Network resource bodies. No arbitrary URLs or controller JSON."""

from copy import deepcopy
import json
import re
from uuid import UUID

from fastapi import HTTPException
from . import unifi_config as cfg

DAYS = "MON TUE WED THU FRI SAT SUN".split()
STATES = {"NEW", "INVALID", "ESTABLISHED", "RELATED"}


def require(ok, message="Check the selected settings."):
    if not ok:
        raise HTTPException(422, message)


def schedule(value):
    """One blackout per weekday, expressed as DAY HH:mm-HH:mm or DAY ALL."""
    if value == "Off":
        return None
    days = {}
    for entry in value.split(","):
        m = re.fullmatch(
            r"([A-Z]{3}) (ALL|([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d)", entry.strip()
        )
        require(
            m and m[1] in DAYS and m[1] not in days, "Choose each day once and use 24-hour times."
        )
        d = days[m[1]] = dict(day=m[1], type="ALL_DAY")
        if m[2] != "ALL":
            start, end = m[2].split("-")
            require(start < end, "End time must follow start time on the same day.")
            d.update(type="TIME_RANGE", timeRanges=[dict(startTime=start, endTime=end)])
    return {"days": [days[k] for k in DAYS if k in days]}


def schedule_text(data):
    if data is None:
        return "Off"
    try:
        result = []
        for row in data["days"]:
            when = "ALL"
            if row["type"] != "ALL_DAY":
                (period,) = row["timeRanges"]
                when = period["startTime"] + "-" + period["endTime"]
            result.append(row["day"] + " " + when)
        value = ", ".join(result)
        if (
            schedule(value) == dict(days=sorted(data["days"], key=lambda d: DAYS.index(d["day"])))
            and len(data) == 1
        ):
            return value
    except (ValueError, KeyError, TypeError, HTTPException):
        pass
    return None


def extra(kind, d):
    values = {}
    if kind == "wifi":
        network = d.get("network") or {}
        if network == {"type": "NATIVE"}:
            values["network"] = "Native"
        elif network.get("type") == "SPECIFIC" and network.keys() == {"type", "networkId"}:
            values["network"] = network["networkId"]
        s = schedule_text(d.get("blackoutScheduleConfiguration"))
        if s:
            values["blackout"] = s
    if kind == "networks" and d.get("zoneId"):
        values["zoneId"] = d["zoneId"]
    if kind == "firewall":
        for side in ("source", "destination"):
            endpoint = d.get(side) or {}
            if endpoint.get("zoneId"):
                values[side + ".zoneId"] = endpoint["zoneId"]
            f = endpoint.get("trafficFilter") or {}
            if (
                not f
                or f.get("type") == "NETWORK"
                and set(f) == {"type", "networkFilter"}
                and f["networkFilter"].get("matchOpposite") is False
                and len(f["networkFilter"].get("networkIds", [])) == 1
            ):
                values[side + ".network"] = f["networkFilter"]["networkIds"][0] if f else "Any"
            if f.get("type") == "DOMAIN" and f.get("domainFilter", {}).get("type") == "DOMAINS":
                values[side + ".domains"] = ", ".join(f["domainFilter"]["domains"])
            ports = f.get("portFilter") or {}
            if (
                ports.get("type") == "PORTS"
                and ports.get("matchOpposite") is False
                and all(i.get("type") == "PORT_NUMBER" for i in ports["items"])
            ):
                values[side + ".ports"] = ", ".join(str(i["value"]) for i in ports["items"])
        scope = d.get("ipProtocolScope") or {}
        proto = scope.get("protocolFilter")
        if (
            not proto
            or proto.get("type") == "NAMED_PROTOCOL"
            and proto.get("matchOpposite") is False
            and proto.get("protocol") in ({"name": "TCP"}, {"name": "UDP"})
        ):
            values["protocol"] = proto["protocol"]["name"] if proto else "Any"
        if scope.get("ipVersion"):
            values["ipVersion"] = scope["ipVersion"]
        values["states"] = ", ".join(d.get("connectionStateFilter") or []) or "Any"
    return values


async def member(adapter, kind, uid):
    require(
        isinstance(uid, str)
        and any(x["id"] == uid for x in await cfg.collection(adapter, cfg.PATHS[kind])),
        "Choose an item in this site.",
    )


def ports(value):
    numbers = [p.strip() for p in value.split(",")]
    require(
        0 < len(numbers) <= 128
        and all(
            p.isascii() and p.isdigit() and len(p) <= 5 and 1 <= int(p) <= 65535 for p in numbers
        ),
        "Enter comma-separated ports from 1 to 65535.",
    )
    return [dict(type="PORT_NUMBER", value=int(p)) for p in dict.fromkeys(numbers)]


async def change(adapter, body, key, v):
    require(isinstance(v, str) and len(v) <= 2048)
    if key == "network":
        if v != "Native":
            await member(adapter, "networks", v)
        body["network"] = (
            dict(type="NATIVE") if v == "Native" else dict(type="SPECIFIC", networkId=v)
        )
    elif key == "blackout":
        if v == "Off":
            body.pop("blackoutScheduleConfiguration", None)
        else:
            body["blackoutScheduleConfiguration"] = schedule(v)
    elif key == "zoneId":
        await member(adapter, "zones", v)
        body["zoneId"] = v
    elif key == "states":
        if v == "Any":
            body.pop("connectionStateFilter", None)
        else:
            states = [s.strip() for s in v.split(",")]
            require(set(states) <= STATES and len(set(states)) == len(states))
            body["connectionStateFilter"] = states
    elif key == "protocol":
        require(v in {"Any", "TCP", "UDP"})
        scope = body["ipProtocolScope"]
        if v == "Any":
            scope.pop("protocolFilter", None)
        else:
            scope["protocolFilter"] = dict(
                type="NAMED_PROTOCOL", matchOpposite=False, protocol=dict(name=v)
            )
    elif key == "ipVersion":
        require(v in {"IPV4", "IPV6", "IPV4_AND_IPV6"})
        body["ipProtocolScope"]["ipVersion"] = v
    else:
        side, field = key.split(".")
        target = body[side]
        if field == "zoneId":
            await member(adapter, "zones", v)
            target["zoneId"] = v
        elif field == "network":
            if v == "Any":
                target.pop("trafficFilter", None)
            else:
                await member(adapter, "networks", v)
                target["trafficFilter"] = dict(
                    type="NETWORK", networkFilter=dict(matchOpposite=False, networkIds=[v])
                )
        elif field == "domains":
            items = [s.strip() for s in v.split(",")]
            require(all(cfg.validate_value("dns", "domain", "", x) for x in items))
            target["trafficFilter"]["domainFilter"]["domains"] = items
        elif field == "ports":
            target["trafficFilter"]["portFilter"]["items"] = ports(v)
        else:
            raise HTTPException(422, "Unknown condition.")


async def build(adapter, kind, args):
    args = args.copy()
    name = args.pop("name", "")
    require(isinstance(name, str) and cfg.validate_value(kind, "name", "", name))
    body = dict(name=name, enabled=False)
    if kind == "networks":
        vlan = args.pop("vlanId", None)
        require(cfg.validate_value(kind, "vlanId", 0, vlan))
        body.update(management="UNMANAGED", vlanId=vlan)
    elif kind == "dns":
        value = args.pop("address", "")
        field = "ipv6Address" if ":" in str(value) else "ipv4Address"
        require(
            isinstance(value, str)
            and cfg.validate_value(kind, "domain", "", name)
            and cfg.validate_value(kind, field, "", value)
        )
        body = dict(
            type="A_RECORD" if field == "ipv4Address" else "AAAA_RECORD",
            domain=name,
            enabled=False,
            **{field: value},
        )
    elif kind == "zones":
        body = dict(name=name, networkIds=[])
    elif kind == "lists":
        body = dict(name=name, type="PORTS", items=ports(str(args.pop("ports", ""))))
    elif kind == "acl":
        network = args.pop("network", "")
        await member(adapter, "networks", network)
        body.update(
            type="IPV4", action="BLOCK", sourceFilter=dict(type="NETWORKS", networkIds=[network])
        )
    elif kind == "wifi":
        try:
            uid = UUID(str(args.pop("template", "")))
        except ValueError:
            raise HTTPException(422, "Choose a broadcast.") from None
        original = await cfg.resource(adapter, kind, uid)
        require(
            cfg.can_edit(kind, original)
            and original["securityConfiguration"]["type"] != "OPEN"
            and args.pop("revision", "") == cfg.token(kind, original),
            "Select a current protected broadcast.",
        )
        body = deepcopy({k: v for k, v in original.items() if k in cfg.WRITABLE[kind]})
        body.update(name=name, enabled=False)
        await change(adapter, body, "network", args.pop("network", ""))
    elif kind == "firewall":
        body.update(
            action={"type": "BLOCK"},
            source={},
            destination={},
            ipProtocolScope=dict(ipVersion="IPV4_AND_IPV6"),
            loggingEnabled=True,
        )
        for key in ("source.zoneId", "destination.zoneId", "protocol"):
            await change(adapter, body, key, args.pop(key, ""))
        if args.get("ports"):
            require(body["ipProtocolScope"].get("protocolFilter"))
            body["destination"]["trafficFilter"] = dict(
                type="PORT",
                portFilter=dict(
                    type="PORTS", matchOpposite=False, items=ports(str(args.pop("ports")))
                ),
            )
    require(not args, "Unexpected fields.")
    return body


async def create_item(adapter, kind, args):
    body = await build(adapter, kind, args)
    items = await cfg.collection(adapter, cfg.PATHS[kind])
    for item in items:
        if (
            (item.get("name") or item.get("domain") or "").casefold() == args["name"].casefold()
            or kind == "networks"
            and body["vlanId"] == item.get("vlanId")
        ):
            raise HTTPException(409, "That name, domain or VLAN already exists.")
    created = await cfg.site_request(adapter, cfg.PATHS[kind], create=True, network_update=body)
    try:
        uid = UUID(created["id"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(502, "Creation unverified. Refresh before retrying.") from None
    saved = await cfg.resource(adapter, kind, uid)
    if any(saved.get(k) != v for k, v in body.items()):
        raise HTTPException(502, "Creation unverified. Refresh before retrying.")
    return uid


async def remove_item(adapter, kind, uid, revision):
    path = cfg.PATHS[kind]
    d = await cfg.resource(adapter, kind, uid)
    if not cfg.can_edit(kind, d) or revision != cfg.token(kind, d):
        raise HTTPException(409, "Changed or protected item.")
    if d.get("enabled") or kind == "zones" and d.get("networkIds"):
        raise HTTPException(409, "Disable the item or empty the zone before deletion.")
    if kind == "networks":
        refs = await cfg.site_request(adapter, f"{path}/{uid}/references")
        if not isinstance(refs.get("referenceResources"), list) or any(
            r.get("referenceCount", 1) for r in refs["referenceResources"]
        ):
            raise HTTPException(409, "Check network references before deletion.")
    if kind in ("zones", "lists"):
        for group in ("firewall", "acl", "networks"):
            if str(uid) in json.dumps(await cfg.collection(adapter, cfg.PATHS[group])):
                raise HTTPException(409, "Remove references before deletion.")
    if cfg.token(kind, await cfg.resource(adapter, kind, uid)) != revision:
        raise HTTPException(409, "Item changed. Refresh before deletion.")
    await cfg.site_request(adapter, f"{path}/{uid}", delete=True)
    if any(i["id"] == str(uid) for i in await cfg.collection(adapter, path)):
        raise HTTPException(502, "Deletion unverified. Check UniFi Network.")
