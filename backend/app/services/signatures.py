"""What an incident looked like, as a short ordered list of tokens for finding similar ones.

Pure. A token is built only from the fixed words below, whole speeds in Mbps and a size range,
so no device name, address, port, check target or log text can reach one. Tenant scope is the
caller's job: pass the signals of one incident and no tenant id.

incident["signals"] holds plain rows: kind, at, and for some kinds one detail.
  speed_drop          from_mbps, to_mbps
  downstream_offline  count of devices
  check_failed        check_kind
  config_change       area, a configuration path such as "ip/firewall/filter"
A row of an unknown kind, without a time, or without a usable detail adds nothing. An unlisted
check kind or configuration section becomes "other".

Bounds: one pass over the rows and a sort of the distinct tokens. At most MAX_TOKENS come back.
"""

SIGNALS = (
    "errors_rising",
    "speed_drop",
    "packet_loss",
    "flapping",
    "link_down",
    "device_offline",
    "downstream_offline",
    "check_failed",
    "config_change",
    "firmware_change",
    "remote_snmp",
    "vantage_lost",
)
MAX_TOKENS = 12
MAX_MBPS = 1_000_000
CHECK_KINDS = ("ping", "traceroute", "dns", "http", "tcp", "certificate")
# Top-level RouterOS configuration sections.
AREAS = (
    "interface",
    "ip",
    "ipv6",
    "routing",
    "system",
    "queue",
    "tool",
    "ppp",
    "mpls",
    "user",
    "snmp",
    "certificate",
    "radius",
    "port",
    "log",
    "caps-man",
)
_RANGES = ((21, "21+"), (6, "6-20"), (2, "2-5"), (1, "1"))


def _whole(value):
    return type(value) is int and 0 < value <= MAX_MBPS


def _listed(value, allowed):
    return value if isinstance(value, str) and value in allowed else "other"


def _detail(row):
    """The part after the colon, "" for a plain signal, or None when the row says nothing."""
    kind = row["kind"]
    if kind == "speed_drop":
        before, after = row.get("from_mbps"), row.get("to_mbps")
        return f"{before}>{after}" if _whole(before) and _whole(after) and after < before else None
    if kind == "downstream_offline":
        count = row.get("count")
        return count if type(count) is int and count > 0 else None
    if kind == "check_failed":
        return _listed(row.get("check_kind"), CHECK_KINDS)
    if kind == "config_change":
        area = row.get("area")
        top = (
            area.lower().lstrip("/").replace(" ", "/").split("/")[0]
            if isinstance(area, str)
            else None
        )
        return _listed(top, AREAS)
    return ""


def signature(incident) -> list[str]:
    """Unique tokens ordered by the first time each was seen, then by token. At most 12."""
    first, offline = {}, 0
    for row in incident.get("signals") or ():
        kind, at = row.get("kind"), row.get("at")
        if not isinstance(kind, str) or kind not in SIGNALS or at is None:
            continue
        detail = _detail(row)
        if detail is None:
            continue
        if kind == "downstream_offline":
            # One outage that grows is one token: its first time and its largest size.
            offline, token = max(offline, detail), kind
        else:
            token = f"{kind}:{detail}" if detail else kind
        if token not in first or at < first[token]:
            first[token] = at
    if offline:
        size = next(name for least, name in _RANGES if offline >= least)
        first[f"downstream_offline:{size}"] = first.pop("downstream_offline")
    return [token for _, token in sorted((at, token) for token, at in first.items())][:MAX_TOKENS]
