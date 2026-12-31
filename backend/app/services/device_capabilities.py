"""What one caller can use on one device's page, and why not.

Only capabilities checked against the routes that serve them are listed. This
is not the inventory contract's capability list: that one names what an
integration adapter can fetch from its source, and says nothing about, for
example, the alerts TOD itself keeps for a device of any kind.
"""

from collections.abc import Callable

from fastapi import HTTPException

from app.schemas.device import DeviceResponse

_KINDS = ("routeros", "snmp", "proxmox")
# Per capability: the device kinds that have it (None for every kind), then the
# access its routes ask beyond reading the device: the lowest role for a person
# and the scope for an API key (None refuses keys).
_LISTED: dict[str, tuple[tuple[str, ...] | None, str, str | None]] = {
    "inventory": (None, "viewer", "devices:read"),
    "alerts": (None, "viewer", "alerts:read"),
    "configuration": (("routeros",), "viewer", "config:read"),
    "backups": (("routeros",), "viewer", "config:read"),
    "terminal": (("routeros",), "operator", None),
    "firmware": (("routeros",), "viewer", "firmware:write"),
}
# How a refusal names each capability that only some kinds of device have.
_NAMED = {
    "configuration": "the configuration editor",
    "backups": "backup and restore",
    "terminal": "a remote session",
}
# These talk to the device while the operator waits.
_LIVE = {"configuration"}
_REASONS = {
    "denied": "Your role or API key does not include this.",
    "unavailable": "The device is not online.",
    "unknown": "TOD does not recognize this kind of device.",
    "unsupported": "Not offered for this kind of device.",
}


def provider(device: DeviceResponse) -> str:
    if device.unifi_linked:
        return "unifi"
    return device.device_type if device.device_type in _KINDS else "unknown"


def offered(name: str, kind: str) -> bool:
    """Whether this kind of device has the capability at all. The menu and the routes both ask here."""
    kinds = _LISTED[name][0]
    return kinds is None or kind in kinds


def require(name: str, device_type: str) -> None:
    """Refuse a device of a kind without the capability. Call before anything reaches the device."""
    if not offered(name, device_type):
        raise HTTPException(
            409, f"This device is not a RouterOS device, so {_NAMED[name]} is not available."
        )


def answer(device: DeviceResponse, permitted: Callable[[str, str | None], bool]) -> dict:
    """Advice for menus, denial first. Each route still checks its own access."""
    kind = provider(device)
    items = []
    for name, (_, role, scope) in _LISTED.items():
        if not permitted(role, scope):
            state = "denied"
        elif not offered(name, kind):
            state = "unknown" if kind == "unknown" else "unsupported"
        elif name in _LIVE and device.status != "online":
            state = "unavailable"
        else:
            state = "supported"
        items.append({"id": name, "state": state, "reason": _REASONS.get(state)})
    return {"provider": kind, "capabilities": items}
