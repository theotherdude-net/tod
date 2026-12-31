"""One short-lived request per phone. Never move desktop cookies or key material."""

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.schemas.mfa import FactorPending
from app.schemas.phone_signin import PhoneApproval, PhoneRequest, PhoneStart, PhoneStatus
from app.services import mfa
from app.services.auth import is_token_revoked

TTL = 120
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

# A stale browser, delayed assertion or simultaneous claim cannot overwrite a newer
# request. Neither reading nor approving a code can extend its original expiry.
TRANSITION = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == '' then return redis.call('DEL', KEYS[1]) end
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
return 1
"""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def expired() -> HTTPException:
    return HTTPException(403, "This code is invalid or expired. Show a new code on your phone.")


async def start(redis: Redis, origin: str) -> PhoneStart:
    secret = secrets.token_urlsafe(32)
    raw = json.dumps({"origin": origin, "owner": digest(secret), "state": "waiting"})
    for _ in range(4):
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        if await redis.set("phone:" + digest(code), raw, ex=TTL, nx=True):
            return PhoneStart(code=code, phone_secret=secret, expires_in=TTL)
    raise HTTPException(503, "Could not start phone sign-in. Try again later.")


@dataclass(frozen=True)
class Request:
    key: str
    raw: str
    data: dict

    async def transition(self, redis: Redis, **changes) -> "Request":
        updated = {**self.data, **changes}
        encoded = json.dumps(updated) if changes else ""
        if not await redis.eval(TRANSITION, 1, self.key, self.raw, encoded):
            raise expired()
        return Request(self.key, encoded, updated)


async def read(redis: Redis, origin: str, code: str, secret: str | None = None) -> Request:
    key = "phone:" + digest(code)
    raw = await redis.get(key)
    if not raw:
        raise expired()
    data = json.loads(raw)
    if data["origin"] != origin:
        raise expired()
    if secret is None:
        if data["state"] != "waiting":
            raise expired()
    elif not secrets.compare_digest(data["owner"], digest(secret)):
        raise expired()
    return Request(key, raw, data)


async def approve(
    db: AsyncSession,
    redis: Redis,
    user: User,
    origin: str,
    issued_at: float,
    body: PhoneApproval,
    *,
    use_passkey: bool,
) -> FactorPending | None:
    request = await read(redis, origin, body.code)
    if use_passkey:
        # Bind both the user and the original phone, even if a short code is reused.
        purpose = f"{request.key}:{request.data['owner']}:{user.id}"
        if not body.answer:
            return await mfa.start(db, redis, user, origin, "verify", purpose)
        result = await mfa.finish(db, redis, origin, body.answer, phone_approval=purpose)
        if not isinstance(result, mfa.Verified) or result.user.id != user.id:
            raise mfa.refused()

    approved = dict(
        user=str(user.id),
        binding=mfa.binding(user),
        issued=issued_at,
        verified=use_passkey,
        policy=await mfa.policy(db, user),
    )
    # A reservation serializes desktop approvals. The phone sees "waiting" until
    # the audit and the passkey counter are durable. On failure the reservation expires.
    reserved = await request.transition(redis, state="reserving")
    await mfa.event(db, user, "phone_approved")
    await db.commit()
    await reserved.transition(redis, state="approved", **approved)
    return None


async def approved_user(db: AsyncSession, redis: Redis, request: Request) -> User:
    data = request.data
    if data["state"] != "approved":
        raise expired()
    user = await db.scalar(select(User).where(User.id == uuid.UUID(data["user"])).with_for_update())
    if (
        not user
        or not user.is_active
        or not user.srp_verifier
        or mfa.binding(user) != data["binding"]
        or await is_token_revoked(redis, data["user"], data["issued"])
        or await mfa.policy(db, user) != data["policy"]
        or await mfa.gate(db, user) != ("verify" if data["verified"] else None)
    ):
        raise expired()
    return user


async def status(db: AsyncSession, redis: Redis, origin: str, body: PhoneRequest) -> PhoneStatus:
    request = await read(redis, origin, body.code, body.phone_secret)
    if request.data["state"] != "approved":
        return PhoneStatus(state="waiting")
    user = await approved_user(db, redis, request)
    return PhoneStatus(state="approved", email=user.email)


async def finish(
    db: AsyncSession, redis: Redis, origin: str, body: PhoneRequest
) -> tuple[User, bool]:
    request = await read(redis, origin, body.code, body.phone_secret)
    user = await approved_user(db, redis, request)
    await request.transition(redis)
    user.last_login = datetime.now(UTC)
    await mfa.event(db, user, "phone_signed_in")
    await db.commit()
    return user, request.data["verified"]


async def cancel(redis: Redis, origin: str, body: PhoneRequest) -> None:
    # A simultaneous approval may advance twice, from waiting through reservation.
    for _ in range(3):
        request = await read(redis, origin, body.code, body.phone_secret)
        if await redis.eval(TRANSITION, 1, request.key, request.raw, ""):
            return
    raise expired()
