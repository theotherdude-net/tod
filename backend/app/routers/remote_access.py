"""
Remote access endpoints for WinBox tunnels and SSH terminal sessions.

All routes are tenant-scoped under /api/tenants/{tenant_id}/devices/{device_id}.
RBAC: operator+ required for all endpoints.
"""

import json
import logging
import secrets
import time
import uuid
from typing import Optional

import nats
import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.middleware.rbac import require_operator_or_above
from app.middleware.tenant_context import _check_device_tenant_access as _check_tenant_access
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.schemas.remote_access import (
    ActiveSessionsResponse,
    SSHSessionRequest,
    SSHSessionResponse,
    TunnelStatusItem,
)
from app.schemas.winbox_remote import (
    LIVE_STATES as LIVE_WINBOX_REMOTE_STATES,
    RemoteWinboxSessionItem,
)
from app.routers.winbox_remote import (
    REDIS_PREFIX as WINBOX_REMOTE_PREFIX,
    _close_tunnel,
    _get_device,
    _source_ip,
)
from app.middleware.rate_limit import limiter
from app.services.audit_service import log_action

logger = logging.getLogger(__name__)

router = APIRouter(tags=["remote-access"])

# ---------------------------------------------------------------------------
# Lazy NATS and Redis clients
# ---------------------------------------------------------------------------

_nc: Optional[nats.aio.client.Client] = None
_redis: Optional[aioredis.Redis] = None


async def _get_nats() -> nats.aio.client.Client:
    """Get or create a shared NATS client."""
    global _nc
    if _nc is None or _nc.is_closed:
        _nc = await nats.connect(settings.NATS_URL)
    return _nc


async def _get_redis() -> aioredis.Redis:
    """Get or create a shared Redis client."""
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _winbox_remote_item_for_device(
    raw: Optional[str], tenant_id: uuid.UUID, device_id: uuid.UUID
) -> Optional[RemoteWinboxSessionItem]:
    """Decode one winbox-remote:* record, keeping it only if it belongs to this device.

    Remote WinBox keys are winbox-remote:{session_id}; the device is only recorded in
    the value, so the caller scans the prefix and this decides membership. A record
    that will not decode is skipped rather than failing the whole panel.
    """
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("device_id") != str(device_id) or data.get("tenant_id") != str(tenant_id):
        return None
    if data.get("status") not in LIVE_WINBOX_REMOTE_STATES:
        return None
    try:
        return RemoteWinboxSessionItem(**data)
    except Exception as exc:
        logger.warning("skipping malformed winbox-remote record: %s", type(exc).__name__)
        return None


# ---------------------------------------------------------------------------
# POST /winbox-session — Retired direct workstation WinBox route
# ---------------------------------------------------------------------------


@router.post(
    "/tenants/{tenant_id}/devices/{device_id}/winbox-session",
    summary="Retired direct WinBox tunnel",
    dependencies=[Depends(require_operator_or_above)],
)
@limiter.limit("10/minute")
async def open_winbox_session(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Keep the old route scoped; never open a workstation-accessible tunnel."""
    await _check_tenant_access(current_user, tenant_id, db)
    await _get_device(db, tenant_id, device_id)
    raise HTTPException(status.HTTP_410_GONE, "Use WinBox in the browser")


# ---------------------------------------------------------------------------
# POST /ssh-session — Create a single-use Redis token for SSH WebSocket
# ---------------------------------------------------------------------------


@router.post(
    "/tenants/{tenant_id}/devices/{device_id}/ssh-session",
    response_model=SSHSessionResponse,
    summary="Create a single-use SSH WebSocket session token",
    dependencies=[Depends(require_operator_or_above)],
)
@limiter.limit("10/minute")
async def open_ssh_session(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    request: Request,
    body: SSHSessionRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SSHSessionResponse:
    """
    Generates a single-use token (120s TTL) stored in Redis that authorises
    the WebSocket SSH relay to accept a connection for this device.

    Requires operator role or above.
    """
    await _check_tenant_access(current_user, tenant_id, db)
    await _get_device(db, tenant_id, device_id)
    source_ip = _source_ip(request)

    # TODO(defense-in-depth): No API-side SSH session count check is performed here.
    # SSH session limits (per-user, per-device, global) are enforced at the poller/SSH
    # relay level on WebSocket connect. There is currently no NATS subject that exposes
    # SSH session counts to the API (tunnel.status.list only covers WinBox tunnels).
    # When such a subject is added, query it here before issuing the token and raise
    # HTTPException(429) if limits are exceeded, providing earlier feedback to the client.

    try:
        await log_action(
            db,
            tenant_id,
            current_user.user_id,
            "ssh_session_open",
            resource_type="device",
            resource_id=str(device_id),
            device_id=device_id,
            details={"source_ip": source_ip, "cols": body.cols, "rows": body.rows},
            ip_address=source_ip,
        )
    except Exception as exc:
        logger.warning("Audit operation failed (%s)", type(exc).__name__)

    token = secrets.token_urlsafe(32)
    token_payload = json.dumps(
        {
            "device_id": str(device_id),
            "tenant_id": str(tenant_id),
            "user_id": str(current_user.user_id),
            "source_ip": source_ip,
            "cols": body.cols,
            "rows": body.rows,
            "created_at": int(time.time()),
        }
    )

    try:
        rd = await _get_redis()
        await rd.set(f"ssh:token:{token}", token_payload, ex=120)
    except Exception as exc:
        logger.error("Redis write failed for SSH token: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Session store unavailable"
        )

    return SSHSessionResponse(
        token=token,
        websocket_url=f"/ws/ssh?token={token}",
    )


# ---------------------------------------------------------------------------
# DELETE /winbox-session/{tunnel_id} — Close a WinBox tunnel (idempotent)
# ---------------------------------------------------------------------------


@router.delete(
    "/tenants/{tenant_id}/devices/{device_id}/winbox-session/{tunnel_id}",
    summary="Close a WinBox tunnel",
    dependencies=[Depends(require_operator_or_above)],
)
async def close_winbox_session(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    tunnel_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Instructs the poller to close the given WinBox tunnel.
    Idempotent — does not error if the tunnel is already closed.
    Requires operator role or above.
    """
    await _check_tenant_access(current_user, tenant_id, db)
    if not await _close_tunnel(tunnel_id, tenant_id, device_id):
        raise HTTPException(503, "Tunnel close unconfirmed. Retry termination.")
    source_ip = _source_ip(request)

    try:
        await log_action(
            db,
            tenant_id,
            current_user.user_id,
            "winbox_tunnel_close",
            resource_type="device",
            resource_id=str(device_id),
            device_id=device_id,
            details={"tunnel_id": tunnel_id, "source_ip": source_ip},
            ip_address=source_ip,
        )
    except Exception as exc:
        logger.warning("Audit operation failed (%s)", type(exc).__name__)

    return {"status": "closed"}


# ---------------------------------------------------------------------------
# GET /sessions — List active WinBox tunnels and SSH sessions
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/devices/{device_id}/sessions",
    response_model=ActiveSessionsResponse,
    summary="List active WinBox tunnels and SSH sessions for a device",
    dependencies=[Depends(require_operator_or_above)],
)
async def list_sessions(
    tenant_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ActiveSessionsResponse:
    """
    Queries the poller via NATS for active WinBox tunnels for this device.
    SSH sessions are not tracked server-side (token-based, single-use).
    Requires operator role or above.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    tunnels: list[TunnelStatusItem] = []
    try:
        nc = await _get_nats()
        payload = json.dumps({"device_id": str(device_id), "tenant_id": str(tenant_id)}).encode()
        msg = await nc.request("tunnel.status.list", payload, timeout=10)
        raw = json.loads(msg.data)
        if isinstance(raw, list):
            tunnels = [TunnelStatusItem(**item) for item in raw]
    except Exception as exc:
        logger.warning("tunnel.status.list NATS request failed: %s", type(exc).__name__)
        # Return empty list rather than error — poller may be unavailable

    # Query Redis for remote winbox (browser) sessions for this device.
    # Keys are winbox-remote:{session_id} — there is no device_id in the key, so the
    # device filter has to come from the stored record. Scanning the prefix and
    # filtering keeps the key format untouched, which matters because changing it
    # would strand every key already live in a running deployment.
    remote_winbox: list[RemoteWinboxSessionItem] = []
    try:
        rd = await _get_redis()
        pattern = f"{WINBOX_REMOTE_PREFIX}*"
        cursor = "0"
        while True:
            cursor, keys = await rd.scan(cursor=cursor, match=pattern, count=100)
            for key in keys:
                raw = await rd.get(key)
                item = _winbox_remote_item_for_device(raw, tenant_id, device_id)
                if item is not None:
                    remote_winbox.append(item)
            if cursor == "0" or cursor == 0:
                break
    except Exception as exc:
        logger.warning("Redis winbox-remote scan failed: %s", type(exc).__name__)

    return ActiveSessionsResponse(
        winbox_tunnels=tunnels,
        ssh_sessions=[],
        remote_winbox_sessions=remote_winbox,
    )
