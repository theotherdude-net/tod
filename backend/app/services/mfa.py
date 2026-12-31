"""Local passkeys and recovery. All enrollment changes hold the user's row lock."""

import hashlib
import ipaddress
import json
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
import webauthn
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.config import settings
from app.middleware.tenant_context import CurrentUser
from app.models.user import User
from app.schemas.mfa import (
    FactorAnswer,
    FactorChange,
    FactorManagement,
    FactorPending,
    FactorPrompt,
    FactorSettings,
    PasskeyInfo,
)
from app.services.audit_service import log_action
from app.services.auth import TOKEN_REVOCATION_PREFIX, is_token_revoked, revoke_user_tokens

MAX_KEYS = 5
TTL = 120
UV = UserVerificationRequirement.REQUIRED


def required(policy: str | None, role: str) -> bool:
    if role == "super_admin":
        return False
    return policy == "everyone" or (policy == "privileged" and role in ("tenant_admin", "operator"))


def canonical_origin(origins: list[str], base: str, *, allow_ip: bool = False) -> str | None:
    """Trust configured origins only. Never infer a relying party from a request host."""
    if not origins or any(not o.startswith("https://") for o in origins):
        return None
    origin = origins[0] if len(origins) == 1 else base.rstrip("/")
    if origin not in origins:
        return None
    try:
        parsed = urlsplit(origin)
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        return None
    if not host or len(host) > 253 or port == 0:
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Browser origins use ASCII DNS labels. Reject wildcard and numeric host forms.
        if host.split(".")[-1].isnumeric() or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        ):
            return None
        authority = host
    else:
        if not allow_ip:
            return None
        authority = f"[{address}]" if address.version == 6 else str(address)
    canonical = "https://" + authority + (f":{port}" if port and port != 443 else "")
    return origin if origin == canonical else None


def check_origin(origin: str | None, site: str | None, *, allow_ip: bool = False) -> str:
    expected = canonical_origin(
        settings.get_cors_origins(), settings.APP_BASE_URL, allow_ip=allow_ip
    )
    if not expected or origin != expected or site not in (None, "same-origin"):
        raise HTTPException(403, "Open TOD at its configured secure sign-in address and try again.")
    return expected


def new_codes() -> list[str]:
    codes = []
    for _ in range(8):
        value = secrets.token_hex(16).upper()
        codes.append("-".join(value[i : i + 8] for i in range(0, len(value), 8)))
    return codes


def code_hash(value: str) -> bytes:
    return hashlib.sha256(value.replace("-", "").upper().encode()).digest()


def binding(user: User) -> str:
    """Invalidate pending actions on credential or membership changes."""
    identity = [
        str(user.id),
        user.email,
        str(user.tenant_id),
        user.role,
        user.srp_verifier.hex() if user.srp_verifier else user.hashed_password,
    ]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


async def proof_scope(redis: Redis, user: User, purpose: str, verified: bool) -> str:
    """Scope the existing single-use proof to the current account and session generation."""
    revoked = await redis.get(TOKEN_REVOCATION_PREFIX + str(user.id))
    return f"v2:{purpose}:{binding(user)}:{int(verified)}:{revoked or 0}"


def refused() -> HTTPException:
    return HTTPException(403, "Verification failed or expired. Start again.")


async def actor(db: AsyncSession, redis: Redis, current: CurrentUser) -> User:
    user = await db.scalar(select(User).where(User.id == current.user_id).with_for_update())
    if (
        not user
        or not user.is_active
        or not user.srp_verifier
        or user.tenant_id != current.tenant_id
        or user.role != current.role
        or not current.issued_at
        or await is_token_revoked(redis, str(user.id), current.issued_at)
    ):
        raise refused()
    return user


async def gate(db: AsyncSession, user: User) -> str | None:
    """One bounded lookup on sign-in or refresh. Personal enrollment always wins."""
    setting = await db.scalar(
        text("""
        SELECT COALESCE(
          (SELECT 'passkey' FROM account_passkeys WHERE user_id=:user LIMIT 1),
          (SELECT policy FROM organization_mfa WHERE tenant_id=:tenant)
        )
    """),
        {"user": user.id, "tenant": user.tenant_id},
    )
    if setting == "passkey":
        return "verify"
    return "create" if required(setting, user.role) else None


async def event(db: AsyncSession, user: User, action: str, resource_id: str | None = None):
    await log_action(
        db,
        user.tenant_id or uuid.UUID(int=0),
        user.id,
        action,
        resource_type="auth",
        resource_id=resource_id or str(user.id),
        transactional=True,
        required=True,
    )


@dataclass(frozen=True)
class Key:
    id: uuid.UUID
    name: str
    created_at: datetime
    rp_id: str
    credential_id: bytes
    public_key: bytes
    sign_count: int


async def keys(db: AsyncSession, user: User) -> list[Key]:
    rows = await db.execute(
        text("""
        SELECT id,name,created_at,rp_id,credential_id,public_key,sign_count FROM account_passkeys
        WHERE user_id=:user ORDER BY created_at,id LIMIT :limit
    """),
        {"user": user.id, "limit": MAX_KEYS},
    )
    return [Key(**row) for row in rows.mappings()]


async def policy(db: AsyncSession, user: User) -> str:
    if not user.tenant_id or user.role == "super_admin":
        return "optional"
    return (
        await db.scalar(
            text("SELECT policy FROM organization_mfa WHERE tenant_id=:tenant"),
            {"tenant": user.tenant_id},
        )
        or "optional"
    )


async def status(db: AsyncSession, user: User) -> FactorSettings:
    level = await policy(db, user)
    origin = canonical_origin(settings.get_cors_origins(), settings.APP_BASE_URL)
    current = await keys(db, user)
    count = await db.scalar(
        text("SELECT count(*) FROM mfa_recovery_codes WHERE user_id=:user"), {"user": user.id}
    )
    return FactorSettings(
        phone_origin=canonical_origin(
            settings.get_cors_origins(), settings.APP_BASE_URL, allow_ip=True
        ),
        available=bool(origin and all(k.rp_id == urlsplit(origin).hostname for k in current)),
        policy=level,
        required=required(level, user.role),
        can_set_policy=bool(user.role == "tenant_admin" and user.tenant_id),
        passkeys=[PasskeyInfo.model_validate(k, from_attributes=True) for k in current],
        recovery_count=count,
    )


async def issue_codes(db: AsyncSession, user: User) -> list[str]:
    await db.execute(text("DELETE FROM mfa_recovery_codes WHERE user_id=:user"), {"user": user.id})
    codes = new_codes()
    await db.execute(
        text("INSERT INTO mfa_recovery_codes(user_id,digest) VALUES(:user,:digest)"),
        [{"user": user.id, "digest": code_hash(c)} for c in codes],
    )
    return codes


async def start(
    db: AsyncSession,
    redis: Redis,
    user: User,
    origin: str,
    action: str,
    purpose: str,
    server_proof: str | None = None,
    recovery_digest: str | None = None,
) -> FactorPending:
    existing = await keys(db, user)
    rp_id = urlsplit(origin).hostname
    if any(k.rp_id != rp_id for k in existing):
        raise HTTPException(
            403, "Open TOD with the same hostname you used to register your passkey."
        )
    descriptors = [PublicKeyCredentialDescriptor(id=k.credential_id) for k in existing]
    if action == "verify":
        if not existing:
            raise refused()
        options = webauthn.generate_authentication_options(
            rp_id=rp_id, allow_credentials=descriptors, user_verification=UV, timeout=TTL * 1000
        )
    else:
        if action == "create" and len(existing) >= MAX_KEYS:
            raise HTTPException(409, "Remove a passkey before adding another.")
        options = webauthn.generate_registration_options(
            rp_id=rp_id,
            rp_name="The Other Dude",
            user_name=user.email,
            user_id=user.id.bytes,
            timeout=TTL * 1000,
            exclude_credentials=descriptors,
            authenticator_selection=AuthenticatorSelectionCriteria(
                user_verification=UV, resident_key=ResidentKeyRequirement.PREFERRED
            ),
        )
    challenge_id = secrets.token_urlsafe(32)
    state = {
        "user": str(user.id),
        "binding": binding(user),
        "issued": time.time(),
        "origin": origin,
        "action": action,
        "purpose": purpose,
        "proof": server_proof,
        "challenge": options.challenge.hex(),
        "policy": await policy(db, user),
        "recovery": recovery_digest,
        "keys": [str(k.id) for k in existing],
    }
    await redis.set("mfa:" + challenge_id, json.dumps(state), ex=TTL)
    return FactorPending(
        server_proof=server_proof,
        mfa=FactorPrompt(
            challenge_id=challenge_id,
            action=action,
            options=json.loads(webauthn.options_to_json(options)),
            can_recover=action == "verify" and purpose in ("login", "setup"),
        ),
    )


def verify_credential(user: User, state: dict, credential: dict, existing: list[Key]):
    """The library checks the signed challenge, RP, origin and user verification."""
    try:
        response = credential.get("response", {})
        if client_data := response.get("clientDataJSON"):
            data = json.loads(webauthn.base64url_to_bytes(client_data))
            if data.get("crossOrigin") or data.get("topOrigin"):
                raise refused()
        expected = dict(
            credential=credential,
            expected_challenge=bytes.fromhex(state["challenge"]),
            expected_rp_id=urlsplit(state["origin"]).hostname,
            expected_origin=state["origin"],
            require_user_verification=True,
        )
        if state["action"] == "verify":
            handle = response.get("userHandle")
            if handle is not None and webauthn.base64url_to_bytes(handle) != user.id.bytes:
                raise refused()
            key = next(
                (
                    k
                    for k in existing
                    if bytes_to_base64url(k.credential_id) == credential.get("id")
                ),
                None,
            )
            if not key:
                raise refused()
            result = webauthn.verify_authentication_response(
                **expected,
                credential_public_key=key.public_key,
                credential_current_sign_count=key.sign_count,
            )
            if result.credential_id != key.credential_id:
                raise refused()
            return result
        registration = webauthn.verify_registration_response(**expected)
        if (
            bytes_to_base64url(registration.credential_id) != credential.get("id")
            or not 0 < len(registration.credential_id) <= 1023
            or not 0 < len(registration.credential_public_key) <= 4096
        ):
            raise refused()
        return registration
    except Exception:
        # The parsers can fail on untrusted nested JSON, CBOR, certificates or key data.
        # Don't return library messages or submitted values to the caller or a log.
        raise refused() from None


@dataclass(frozen=True)
class Verified:
    user: User
    purpose: str
    proof: str | None
    codes: list[str] | None


async def finish(
    db: AsyncSession,
    redis: Redis,
    origin: str,
    body: FactorAnswer,
    *,
    phone_approval: str | None = None,
) -> Verified | FactorPending:
    raw = await redis.getdel("mfa:" + body.challenge_id)
    if not raw:
        raise refused()
    state = json.loads(raw)
    # A phone assertion belongs only to the corresponding signed-in desktop action.
    purpose = state["purpose"]
    if (phone_approval is not None or purpose.startswith("phone:")) and phone_approval != purpose:
        raise refused()
    user = await db.scalar(
        select(User).where(User.id == uuid.UUID(state["user"])).with_for_update()
    )
    if (
        not user
        or not user.is_active
        or state["origin"] != origin
        or state["binding"] != binding(user)
        or await is_token_revoked(redis, state["user"], state["issued"])
        or state["policy"] != await policy(db, user)
    ):
        raise refused()
    existing = await keys(db, user)
    if state["keys"] != [str(k.id) for k in existing]:
        raise refused()
    action = state["action"]
    if body.recovery_code:
        if action != "verify" or purpose not in ("login", "setup"):
            raise refused()
        digest = code_hash(body.recovery_code)
        if not await db.scalar(
            text("""
            SELECT 1 FROM mfa_recovery_codes WHERE user_id=:user AND digest=:digest
        """),
            {"user": user.id, "digest": digest},
        ):
            raise refused()
        # Reserve no account changes here. Canceling the registration leaves recovery usable.
        return await start(
            db, redis, user, origin, "replace", purpose, state["proof"], digest.hex()
        )

    result = verify_credential(user, state, body.credential, existing)
    if action == "verify":
        await db.execute(
            text("""
            UPDATE account_passkeys SET sign_count=:counter
            WHERE user_id=:user AND credential_id=:credential
        """),
            {"counter": result.new_sign_count, "user": user.id, "credential": result.credential_id},
        )
        await event(db, user, "mfa_verified")
        return Verified(user, purpose, state["proof"], None)

    if action == "replace":
        consumed = await db.scalar(
            text("""
            DELETE FROM mfa_recovery_codes WHERE user_id=:user AND digest=:digest RETURNING 1
        """),
            {"user": user.id, "digest": bytes.fromhex(state["recovery"])},
        )
        if not consumed:
            raise refused()
        await db.execute(
            text("DELETE FROM account_passkeys WHERE user_id=:user"), {"user": user.id}
        )
    elif len(existing) >= MAX_KEYS:
        raise refused()
    key = await db.scalar(
        text("""
        INSERT INTO account_passkeys (user_id,name,rp_id,credential_id,public_key,sign_count)
        VALUES(:user,:name,:rp,:credential,:public_key,:counter)
        ON CONFLICT (credential_id) DO NOTHING RETURNING id
    """),
        dict(
            user=user.id,
            name=body.name,
            rp=urlsplit(origin).hostname,
            credential=result.credential_id,
            public_key=result.credential_public_key,
            counter=result.sign_count,
        ),
    )
    if not key:
        raise HTTPException(409, "That passkey is already registered.")
    codes = await issue_codes(db, user) if action == "replace" or not existing else None
    await event(db, user, "mfa_recovered" if action == "replace" else "mfa_passkey_added", str(key))
    await revoke_user_tokens(redis, str(user.id))
    return Verified(user, purpose, state["proof"], codes)


async def manage(
    db: AsyncSession, redis: Redis, user: User, origin: str, body: FactorManagement
) -> FactorChange | FactorPending:
    if body.action == "add":
        return await start(db, redis, user, origin, "create", "add")
    info = await status(db, user)
    if body.action == "policy" and not info.can_set_policy:
        raise HTTPException(
            403, "Only an administrator of this organization can change its policy."
        )
    if not info.available or not info.passkeys:
        raise HTTPException(409, "Register a passkey at your secure sign-in address first.")
    if body.action == "policy":
        if not info.recovery_count:
            raise HTTPException(409, "Generate recovery codes before changing the policy.")
        if body.policy == "optional":
            await db.execute(
                text("DELETE FROM organization_mfa WHERE tenant_id=:tenant"),
                {"tenant": user.tenant_id},
            )
        else:
            await db.execute(
                text("""
                INSERT INTO organization_mfa (tenant_id,policy) VALUES (:tenant,:policy)
                ON CONFLICT (tenant_id) DO UPDATE SET policy=EXCLUDED.policy
            """),
                {"tenant": user.tenant_id, "policy": body.policy},
            )
        await event(db, user, "mfa_policy_" + body.policy, str(user.tenant_id))
        return FactorChange(message="Organization sign-in policy saved.")

    if body.action == "codes":
        codes = await issue_codes(db, user)
        await event(db, user, "mfa_codes_replaced")
        return FactorChange(message="Save your new recovery codes.", recovery_codes=codes)

    if not any(k.id == body.key_id for k in info.passkeys):
        raise HTTPException(404, "Passkey not found.")
    if info.required and len(info.passkeys) == 1:
        raise HTTPException(409, "Add another passkey first. Your organization requires one.")
    await db.execute(
        text("DELETE FROM account_passkeys WHERE user_id=:user AND id=:key"),
        {"user": user.id, "key": body.key_id},
    )
    if len(info.passkeys) == 1:
        await db.execute(
            text("DELETE FROM mfa_recovery_codes WHERE user_id=:user"), {"user": user.id}
        )
    await event(db, user, "mfa_passkey_removed", str(body.key_id))
    await revoke_user_tokens(redis, str(user.id))
    return FactorChange(message="Passkey removed.")
