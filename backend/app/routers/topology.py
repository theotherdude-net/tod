"""
Network topology inference endpoint.

Endpoint: GET /api/tenants/{tenant_id}/topology

Builds a topology graph of managed devices by:
1. Querying all devices for the tenant (via RLS)
2. Fetching /ip/neighbor tables from online devices via NATS
3. Matching neighbor addresses to known devices
4. Listing devices that share an IPv4 /24 range. Sharing a range is not a link
5. Caching results in Redis with 5-minute TTL
"""

import asyncio
import ipaddress
import json
import uuid
from typing import Any

import redis.asyncio as aioredis
import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.middleware.rbac import require_scope
from app.config import settings
from app.database import get_db, set_tenant_context
from app.middleware.rbac import require_min_role
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.models.device import Device
from app.services import routeros_proxy

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["topology"])

# ---------------------------------------------------------------------------
# Redis connection (lazy initialized, same pattern as routeros_proxy NATS)
# ---------------------------------------------------------------------------

_redis: aioredis.Redis | None = None
TOPOLOGY_CACHE_TTL = 300  # 5 minutes
# How many routers are asked for their neighbors at once, and how long the map waits for all of them.
NEIGHBOR_READS = 50
NEIGHBOR_SECONDS = 20.0


async def _get_redis() -> aioredis.Redis:
    """Get or create a Redis connection for topology caching."""
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        logger.info("Topology Redis connection established")
    return _redis


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class TopologyNode(BaseModel):
    id: str
    hostname: str
    ip: str
    status: str
    model: str | None
    uptime: str | None


class TopologyEdge(BaseModel):
    source: str
    target: str
    label: str
    directed: bool = False


class AddressRange(BaseModel):
    network: str
    devices: list[str]


class TopologyResponse(BaseModel):
    nodes: list[TopologyNode]
    edges: list[TopologyEdge]
    ranges: list[AddressRange] = []
    # Online routers whose neighbors could not be read, so links may be missing.
    unread: int = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _check_tenant_access(
    current_user: CurrentUser, tenant_id: uuid.UUID, db: AsyncSession
) -> None:
    """Verify the current user is allowed to access the given tenant."""
    if current_user.is_super_admin:
        await set_tenant_context(db, str(tenant_id))
        return
    if current_user.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: you do not belong to this tenant.",
        )


def _format_uptime(seconds: int | None) -> str | None:
    """Convert uptime seconds to a human-readable string."""
    if seconds is None:
        return None
    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _get_subnet_key(ip_str: str) -> str | None:
    """Return the /24 network key for an IPv4 address, or None if invalid."""
    try:
        addr = ipaddress.ip_address(ip_str)
        if isinstance(addr, ipaddress.IPv4Address):
            network = ipaddress.ip_network(f"{ip_str}/24", strict=False)
            return str(network)
    except ValueError:
        pass
    return None


def _build_edges_from_neighbors(
    neighbor_data: dict[str, list[dict[str, Any]]],
    ip_to_device: dict[str, str],
) -> list[TopologyEdge]:
    """Build topology edges from neighbor discovery results.

    Args:
        neighbor_data: Mapping of device_id -> list of neighbor entries.
        ip_to_device: Mapping of IP address -> device_id for known devices.

    Returns:
        De-duplicated list of topology edges.
    """
    seen_edges: set[tuple[str, str]] = set()
    edges: list[TopologyEdge] = []

    for device_id, neighbors in neighbor_data.items():
        for neighbor in neighbors:
            # RouterOS neighbor entry has 'address' (or 'address4') field
            neighbor_ip = neighbor.get("address") or neighbor.get("address4", "")
            if not neighbor_ip:
                continue

            target_device_id = ip_to_device.get(neighbor_ip)
            if target_device_id is None or target_device_id == device_id:
                continue

            # De-duplicate bidirectional edges (A->B and B->A become one edge)
            edge_key = tuple(sorted([device_id, target_device_id]))
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)

            interface_name = neighbor.get("interface", "neighbor")
            edges.append(
                TopologyEdge(
                    source=device_id,
                    target=target_device_id,
                    label=interface_name,
                )
            )

    return edges


def _address_ranges(devices: list[tuple[str, str]]) -> list[AddressRange]:
    """IPv4 /24 ranges that hold two or more of these devices, each device listed once."""
    ranges: dict[str, list[str]] = {}
    for device_id, address in devices:
        if network := _get_subnet_key(address):
            ranges.setdefault(network, []).append(device_id)
    return [AddressRange(network=n, devices=ids) for n, ids in ranges.items() if len(ids) > 1]


async def _read_neighbors(router_ids: list[str]) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Neighbor tables by router, and how many routers did not give theirs in time."""
    if not router_ids:
        return {}, 0
    turn = asyncio.Semaphore(NEIGHBOR_READS)

    async def ask(device_id: str):
        async with turn:
            return await routeros_proxy.execute_command(
                device_id, "/ip/neighbor/print", timeout=10.0
            )

    tasks = {asyncio.create_task(ask(device_id)): device_id for device_id in router_ids}
    try:
        await asyncio.wait(tasks, timeout=NEIGHBOR_SECONDS)
    finally:
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    found = {
        device_id: result.get("data") or []
        for device_id, result in zip(tasks.values(), results, strict=True)
        if isinstance(result, dict) and result.get("success")
    }
    unread = len(router_ids) - len(found)
    if unread:
        logger.warning("Neighbors not read", routers=unread, asked=len(router_ids))
    return found, unread


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/topology",
    response_model=TopologyResponse,
    summary="Get network topology for a tenant",
    dependencies=[require_scope("devices:read")],
)
async def get_topology(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> TopologyResponse:
    """Build and return a network topology graph for the given tenant.

    The topology is inferred from:
    1. LLDP/CDP/MNDP neighbor discovery on online devices
    2. Recorded upstream devices, WireGuard routes and controller uplinks

    Devices without a recorded path that share a /24 range are listed by range.

    Results are cached in Redis with a 5-minute TTL.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    cache_key = f"topology:v4:{tenant_id}"

    # Check Redis cache
    try:
        rd = await _get_redis()
        cached = await rd.get(cache_key)
        if cached:
            data = json.loads(cached)
            return TopologyResponse(**data)
    except Exception as exc:
        logger.warning("Redis cache read failed, computing topology fresh", error=str(exc))

    # Fetch all devices for tenant (RLS enforced via get_db)
    result = await db.execute(
        select(
            Device.id,
            Device.hostname,
            Device.ip_address,
            Device.status,
            Device.model,
            Device.uptime_seconds,
            Device.device_type,
        )
    )
    rows = result.all()

    if not rows:
        return TopologyResponse(nodes=[], edges=[])

    # Build nodes
    nodes: list[TopologyNode] = []
    ip_to_device: dict[str, str] = {}

    for row in rows:
        device_id = str(row.id)
        nodes.append(
            TopologyNode(
                id=device_id,
                hostname=row.hostname,
                ip=row.ip_address,
                status=row.status,
                model=row.model,
                uptime=_format_uptime(row.uptime_seconds),
            )
        )
        ip_to_device[row.ip_address] = device_id

    neighbor_data, unread = await _read_neighbors(
        [str(row.id) for row in rows if row.status == "online" and row.device_type == "routeros"]
    )

    # Build edges from neighbor discovery
    neighbor_edges = _build_edges_from_neighbors(neighbor_data, ip_to_device)

    # One line for each pair, from the most certain source
    connected_pairs: set[tuple[str, str]] = set()
    for edge in neighbor_edges:
        connected_pairs.add(tuple(sorted([edge.source, edge.target])))

    # Use recorded next hops. A non-peer device is not necessarily a VPN hub.
    vpn_edges = []
    routed = set()
    links = await db.execute(
        text("""
        SELECT d.id, COALESCE(p.device_id,d.upstream_id) AS gateway,
               p.device_id IS NOT NULL AS vpn
        FROM devices d
        LEFT JOIN vpn_targets t ON t.device_id=d.id AND t.tenant_id=d.tenant_id
        LEFT JOIN vpn_peers p ON p.id=t.peer_id AND p.tenant_id=d.tenant_id AND p.is_enabled
        WHERE d.tenant_id=:tenant AND (d.upstream_id IS NOT NULL OR p.device_id IS NOT NULL)
    """),
        {"tenant": tenant_id},
    )
    ids = {str(row.id) for row in rows}
    for target, gateway, vpn in links:
        parent, child = str(gateway), str(target)
        if parent not in ids or parent == child:
            continue
        routed.add(child)
        pair = tuple(sorted([parent, child]))
        if pair not in connected_pairs:
            vpn_edges.append(
                TopologyEdge(
                    source=parent,
                    target=child,
                    directed=True,
                    label="WireGuard route" if vpn else "Upstream",
                )
            )
            connected_pairs.add(pair)

    # Controller links take precedence over guesses based on shared addresses.
    reported: set[str] = routed
    from app.integrations.managed_sites import configured
    from app.integrations.observations import read, scope
    from app.integrations.sdk import IntegrationError

    try:
        sources = await configured(tenant_id)
    except IntegrationError:
        logger.warning("Invalid integration configuration for topology")
        sources = []
    valid = {str(row.id) for row in rows if row.device_type == "snmp"}
    for source in sources:
        if not source.monitor or not source.snmp_links:
            continue
        snapshots = {r["subject"]: r["payload"] for r in await read(db, scope(source))}
        mapping = {str(k): str(v) for k, v in source.snmp_links.items() if str(v) in valid}
        for sid in snapshots.get("inventory", {}).get("ids", []):
            info = snapshots.get(sid, {})
            child = mapping.get(sid)
            if not child or info.get("linked_device") != child:
                continue
            reported.add(child)
            parent = mapping.get(info.get("parent"))
            if not parent or parent == child:
                continue
            pair = tuple(sorted([parent, child]))
            if pair not in connected_pairs:
                neighbor_edges.append(
                    TopologyEdge(source=parent, target=child, directed=True, label="UniFi uplink")
                )
                connected_pairs.add(pair)

    topology = TopologyResponse(
        nodes=nodes,
        edges=neighbor_edges + vpn_edges,
        ranges=_address_ranges(
            [(str(row.id), row.ip_address) for row in rows if str(row.id) not in reported]
        ),
        unread=unread,
    )

    # Cache result in Redis
    try:
        rd = await _get_redis()
        await rd.set(cache_key, topology.model_dump_json(), ex=TOPOLOGY_CACHE_TTL)
    except Exception as exc:
        logger.warning("Redis cache write failed", error=str(exc))

    return topology
