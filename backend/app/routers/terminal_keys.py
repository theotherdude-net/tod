"""Manage only the signed-in operator's terminal keys."""

import os
from ipaddress import IPv4Address
import secrets
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.middleware.tenant_context import CurrentUser, _check_tenant_access, get_current_user
from app.models.audit_log import AuditLog
from app.services import terminal_keys as keys
from app.services.api_key_service import hash_key
from app.services.audit_service import log_action

router = APIRouter(prefix="/tenants/{tenant_id}/terminal-keys", tags=["terminal"])


class Enrollment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)
    public_key: str = Field(min_length=1, max_length=8192)


async def owner(
    tenant_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role not in {"viewer", "operator", "tenant_admin", "super_admin"}:
        raise HTTPException(403, "Sign in with a user account.")
    await _check_tenant_access(user, tenant_id, db)
    return user


@router.get("")
async def index(
    tenant_id: UUID, user: CurrentUser = Depends(owner), db: AsyncSession = Depends(get_db)
):
    rows = (
        (
            await db.execute(
                text("""SELECT id,name,fingerprint,created_at FROM terminal_keys
          WHERE user_id=:u AND tenant_id=:t ORDER BY created_at DESC"""),
                {"u": user.user_id, "t": tenant_id},
            )
        )
        .mappings()
        .all()
    )
    host = keys.ROOT / "host"
    bind = IPv4Address(os.getenv("TOD_SSH_BIND", "127.0.0.1"))
    return {
        "address": str(bind),
        "keys": [dict(r) for r in rows],
        "host": host.read_text().strip() if host.exists() else None,
        "port": int(os.getenv("TOD_SSH_PORT", "2222")),
        "loopback": bind.is_loopback,
    }


@router.post("", status_code=201)
async def enroll(
    tenant_id: UUID,
    body: Enrollment,
    user: CurrentUser = Depends(owner),
    db: AsyncSession = Depends(get_db),
):
    if not (keys.ROOT / "host").exists():
        raise HTTPException(503, "Terminal gateway is unavailable.")
    try:
        public, fp = keys.parse_public_key(body.public_key)
    except ValueError as exc:
        raise HTTPException(400, "Use one OpenSSH public key.") from exc
    token = keys.PREFIX + secrets.token_urlsafe(32)
    kid = uuid4()
    params = {
        "id": kid,
        "u": user.user_id,
        "t": tenant_id,
        "name": body.name,
        "fp": fp,
        "h": hash_key(token),
    }
    await db.execute(text("SELECT id FROM users WHERE id=:u FOR UPDATE"), {"u": user.user_id})
    result = await db.execute(
        text("""INSERT INTO terminal_keys(id,user_id,tenant_id,name,fingerprint,token_hash)
        SELECT :id,:u,:t,:name,:fp,:h WHERE (SELECT count(*) FROM terminal_keys WHERE user_id=:u AND tenant_id=:t)<10
        ON CONFLICT DO NOTHING RETURNING id"""),
        params,
    )
    if not result.scalar_one_or_none():
        raise HTTPException(409, "Key already registered or ten-key limit reached.")
    await log_action(
        db, tenant_id, user.user_id, "terminal_enroll", "terminal_key", str(kid), transactional=True
    )
    try:
        keys.publish(kid, tenant_id, public, fp, token, user.role != "viewer")
        await db.commit()
    except Exception:
        keys.public_path(fp).unlink(missing_ok=True)
        (keys.ROOT / str(kid)).unlink(missing_ok=True)
        raise
    return {"id": kid, "fingerprint": fp}


@router.delete("/{key_id}", status_code=204)
async def revoke(
    tenant_id: UUID,
    key_id: UUID,
    user: CurrentUser = Depends(owner),
    db: AsyncSession = Depends(get_db),
):
    fp = (
        await db.execute(
            text("""DELETE FROM terminal_keys WHERE id=:id AND user_id=:u AND tenant_id=:t
        RETURNING fingerprint"""),
            {"id": key_id, "u": user.user_id, "t": tenant_id},
        )
    ).scalar_one_or_none()
    if not fp:
        raise HTTPException(404, "Unknown terminal key.")
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            user_id=user.user_id,
            action="terminal_revoke",
            resource_type="terminal_key",
            resource_id=str(key_id),
        )
    )
    # Request cleanup can run after the 204. Make revocation visible to every
    # worker before removing the gateway files or reporting success.
    await db.commit()
    keys.public_path(fp).unlink(missing_ok=True)
    (keys.ROOT / str(key_id)).unlink(missing_ok=True)
