"""Read-only capability comparison. No production reader or authorization grants."""

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from types import MappingProxyType
from typing import Literal

CORE_MAJOR = 1


@dataclass(frozen=True)
class Feature:
    id: str
    provides: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    version: int = 1
    minimum: int = CORE_MAJOR
    maximum: int = CORE_MAJOR


def validate(features: tuple[Feature, ...]) -> MappingProxyType[str, Feature]:
    """Check compiled declarations before use. Dependencies name provider IDs."""
    providers = {}
    actions = set()
    for feature in sorted(features, key=lambda f: f.id):
        if feature.id in providers:
            raise ValueError(f"duplicate feature {feature.id}")
        if feature.version < 1:
            raise ValueError(f"invalid version for {feature.id}")
        if not feature.minimum <= CORE_MAJOR <= feature.maximum:
            raise ValueError(f"incompatible core contract for {feature.id}")
        for action in feature.actions:
            if action in actions:
                raise ValueError(f"duplicate action {action}")
            actions.add(action)
        providers[feature.id] = feature

    graph = TopologicalSorter()
    for feature in providers.values():
        for dependency in feature.requires:
            if dependency not in providers:
                raise ValueError(f"{feature.id} requires missing provider {dependency}")
        graph.add(feature.id, *feature.requires)
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError(f"dependency cycle: {' -> '.join(exc.args[1])}") from exc
    return MappingProxyType(providers)


_SHARED = ("inventory", "health", "traffic", "alerts", "reports")
_PROVIDERS = validate(
    (
        Feature("routeros", _SHARED + ("configuration", "backups", "terminal", "firmware")),
        Feature("snmp", _SHARED + ("snmp",)),
        Feature("unifi", _SHARED + ("latest_metrics", "clients", "topology", "site_configuration")),
        Feature("proxmox", ("inventory", "latest_metrics", "topology", "storage", "history")),
    )
)


def declared(provider: str) -> tuple[str, ...]:
    """Match the SDK's ordered metadata, including its generic fallback."""
    feature = _PROVIDERS.get(provider)
    return feature.provides if feature else _SHARED


Evidence = Literal["supported", "unsupported", "unavailable", "unknown"]


def effective(
    provider: str,
    capability: str,
    *,
    authorized: bool,
    scope: Literal["organization", "all"],
    enabled: bool,
    evidence: Evidence,
) -> Evidence | Literal["denied", "select_organization", "disabled"]:
    """Project one operation using fresh caller, deployment and device checks.

    The caller owns authorization for the exact scope and target. Only the
    aggregate fleet inventory is in scope for this comparison across tenants.
    """
    if not authorized or scope not in ("organization", "all"):
        return "denied"
    if scope == "all" and capability != "inventory":
        return "select_organization"
    if not enabled:
        return "disabled"
    if capability not in declared(provider):
        return "unsupported" if provider in _PROVIDERS else "unknown"
    return evidence
