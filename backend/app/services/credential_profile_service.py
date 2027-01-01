"""Credential profile service -- business logic for credential profile CRUD.

All functions operate via the app_user engine (RLS enforced).
Tenant isolation is handled automatically by PostgreSQL RLS policies.

Credential policy:
- New writes always use OpenBao Transit encryption (never legacy AES).
- Credential data (passwords, communities, passphrases) is NEVER returned.
- Updating credentials re-encrypts via Transit; linked devices pick up
  new creds on their next poll cycle (no device-level update needed).
"""

import json
import uuid

import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credential_profile import CredentialProfile
from app.models.device import Device
from app.schemas.credential_profile import (
    CredentialProfileCreate,
    CredentialProfileListResponse,
    CredentialProfileResponse,
    CredentialProfileUpdate,
)
from app.services import audit_service
from app.services.crypto import encrypt_credentials_transit
from app.services.ssh_key import SSHKeyError, normalize_private_key

logger = structlog.get_logger("credential_profile_service")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_credential_json(
    data: CredentialProfileCreate | CredentialProfileUpdate,
) -> tuple[dict, str | None]:
    """Build the credential JSON dict and any derived public key fingerprint.

    Returns (credential_json, ssh_public_key_fingerprint). The fingerprint is
    None for every credential type except ssh_key. It is not secret and is
    stored in the clear so operators can identify the stored key, which is never
    readable back through the API.

    For ssh_key, any passphrase is used here to decrypt the key and is then
    discarded -- it is deliberately absent from the returned dict.
    """
    ct = data.credential_type
    if ct == "routeros":
        return {"type": "routeros", "username": data.username, "password": data.password}, None
    elif ct == "ssh_key":
        if not data.username or not data.username.strip() or not data.private_key:
            raise HTTPException(422, "Enter the SSH username and private key together.")
        try:
            normalized, fingerprint = normalize_private_key(
                data.private_key.get_secret_value(),
                data.key_passphrase.get_secret_value() if data.key_passphrase else None,
            )
        except SSHKeyError as exc:
            raise HTTPException(422, str(exc)) from None
        cred: dict = {
            "type": "ssh_key",
            "username": data.username,
            "private_key": normalized,
        }
        if data.password:
            # Retained as a fallback for fleets mid-migration; the poller offers
            # the key first and falls back to this only if the key is rejected.
            cred["password"] = data.password
        return cred, fingerprint
    elif ct == "snmp_v1":
        return {"type": "snmp_v1", "community": data.community}, None
    elif ct == "snmp_v2c":
        return {"type": "snmp_v2c", "community": data.community}, None
    elif ct == "snmp_v3":
        snmp_cred: dict = {
            "type": "snmp_v3",
            "username": data.username,
            "security_level": data.security_level,
        }
        if data.auth_protocol:
            snmp_cred["auth_protocol"] = data.auth_protocol
        if data.auth_passphrase:
            snmp_cred["auth_passphrase"] = data.auth_passphrase
        if data.priv_protocol:
            snmp_cred["priv_protocol"] = data.priv_protocol
        if data.priv_passphrase:
            snmp_cred["priv_passphrase"] = data.priv_passphrase
        return snmp_cred, None
    else:
        raise ValueError(f"Unknown credential_type: {ct}")


def _profile_response(
    profile: CredentialProfile, device_count: int = 0
) -> CredentialProfileResponse:
    """Build a CredentialProfileResponse from an ORM instance."""
    return CredentialProfileResponse(
        id=profile.id,
        name=profile.name,
        description=profile.description,
        credential_type=profile.credential_type,
        ssh_public_key_fingerprint=profile.ssh_public_key_fingerprint,
        device_count=device_count,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


async def _get_profile_or_404(
    db: AsyncSession, tenant_id: uuid.UUID, profile_id: uuid.UUID, *, lock: bool = False
) -> CredentialProfile:
    """Fetch a credential profile by id and tenant, or raise 404."""
    query = select(CredentialProfile).where(
        CredentialProfile.id == profile_id, CredentialProfile.tenant_id == tenant_id
    )
    result = await db.execute(query.with_for_update() if lock else query)
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device credential not found",
        )
    return profile


def _uses_profile(tenant_id: uuid.UUID, profile_id: uuid.UUID):
    return (Device.tenant_id == tenant_id) & or_(
        Device.credential_profile_id == profile_id, Device.ssh_credential_profile_id == profile_id
    )


async def _count_devices(db: AsyncSession, tenant_id: uuid.UUID, profile_id: uuid.UUID) -> int:
    """Count devices linked to a credential profile."""
    result = await db.execute(
        select(func.count(Device.id)).where(_uses_profile(tenant_id, profile_id))
    )
    return result.scalar() or 0


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


async def get_profiles(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    credential_type: str | None = None,
) -> CredentialProfileListResponse:
    """List all credential profiles for a tenant."""
    query = (
        select(CredentialProfile)
        .where(CredentialProfile.tenant_id == tenant_id)
        .order_by(CredentialProfile.name)
    )

    if credential_type:
        query = query.where(CredentialProfile.credential_type == credential_type)

    result = await db.execute(query)
    profiles = list(result.scalars().all())

    # Count both independent assignments in one query, including devices with inline logins.
    device_counts = {}
    if profiles:
        links = union_all(
            *(
                select(column.label("profile_id")).where(
                    Device.tenant_id == tenant_id, column.is_not(None)
                )
                for column in (Device.credential_profile_id, Device.ssh_credential_profile_id)
            )
        ).subquery()
        counts = await db.execute(
            select(links.c.profile_id, func.count()).group_by(links.c.profile_id)
        )
        device_counts = dict(counts.all())

    responses = [_profile_response(p, device_count=device_counts.get(p.id, 0)) for p in profiles]
    return CredentialProfileListResponse(profiles=responses)


async def get_profile(
    db: AsyncSession, tenant_id: uuid.UUID, profile_id: uuid.UUID
) -> CredentialProfileResponse:
    """Fetch a single credential profile."""
    profile = await _get_profile_or_404(db, tenant_id, profile_id)
    dc = await _count_devices(db, tenant_id, profile_id)
    return _profile_response(profile, device_count=dc)


async def create_profile(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    data: CredentialProfileCreate,
    user_id: uuid.UUID,
) -> CredentialProfileResponse:
    """Create a new credential profile with Transit-encrypted credentials."""
    # Build credential JSON and encrypt via OpenBao Transit
    cred_json, key_fingerprint = _build_credential_json(data)
    encrypted = await encrypt_credentials_transit(json.dumps(cred_json), str(tenant_id))

    profile = CredentialProfile(
        tenant_id=tenant_id,
        name=data.name,
        description=data.description,
        credential_type=data.credential_type,
        encrypted_credentials_transit=encrypted,
        ssh_public_key_fingerprint=key_fingerprint,
        # Do NOT set encrypted_credentials (legacy) -- new writes always use Transit
    )
    db.add(profile)
    await db.flush()
    await db.refresh(profile)

    await audit_service.log_action(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        action="credential_profile.create",
        transactional=True,
        required=profile.credential_type == "ssh_key",
        resource_type="credential_profile",
        resource_id=str(profile.id),
        details={"name": profile.name, "type": profile.credential_type},
    )

    return _profile_response(profile, device_count=0)


async def update_profile(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    profile_id: uuid.UUID,
    data: CredentialProfileUpdate,
    user_id: uuid.UUID,
) -> CredentialProfileResponse:
    """Update a credential profile. Re-encrypts credentials if changed."""
    profile = await _get_profile_or_404(db, tenant_id, profile_id, lock=True)
    if (
        data.credential_type
        and data.credential_type != profile.credential_type
        and "ssh_key" in (data.credential_type, profile.credential_type)
    ):
        raise HTTPException(409, "Create a separate credential to change the SSH login type.")
    if profile.credential_type != "ssh_key" and (data.private_key or data.key_passphrase):
        raise HTTPException(422, "Private keys belong in an SSH key credential.")

    # Update name/description if provided
    if data.name is not None:
        profile.name = data.name
    if data.description is not None:
        profile.description = data.description

    # Metadata edits keep the sealed login and its fingerprint.
    fields = data.model_fields_set - {"name", "description"}
    if any(getattr(data, field) is not None for field in fields):
        if data.credential_type is not None:
            profile.credential_type = data.credential_type
        credentials = data.model_copy(update={"credential_type": profile.credential_type})
        cred_json, key_fingerprint = _build_credential_json(credentials)
        encrypted = await encrypt_credentials_transit(json.dumps(cred_json), str(tenant_id))
        profile.encrypted_credentials_transit = encrypted
        profile.encrypted_credentials = None  # Clear legacy
        profile.ssh_public_key_fingerprint = key_fingerprint

    await db.flush()
    await db.refresh(profile)

    dc = await _count_devices(db, tenant_id, profile_id)

    await audit_service.log_action(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        action="credential_profile.update",
        transactional=True,
        required=profile.credential_type == "ssh_key",
        resource_type="credential_profile",
        resource_id=str(profile.id),
        details={
            "name": profile.name,
            "updated_fields": sorted(data.model_fields_set),
        },
    )

    return _profile_response(profile, device_count=dc)


async def delete_profile(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    profile_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    """Delete a credential profile. Returns 409 if devices reference it."""
    profile = await _get_profile_or_404(db, tenant_id, profile_id, lock=True)
    device_count = await _count_devices(db, tenant_id, profile_id)

    if device_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Cannot delete: device credential is assigned to devices",
                "device_count": device_count,
            },
        )

    profile_name = profile.name
    await db.delete(profile)
    await db.flush()

    await audit_service.log_action(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        action="credential_profile.delete",
        transactional=True,
        required=profile.credential_type == "ssh_key",
        resource_type="credential_profile",
        resource_id=str(profile_id),
        details={"name": profile_name},
    )


async def get_profile_devices(
    db: AsyncSession, tenant_id: uuid.UUID, profile_id: uuid.UUID
) -> list[dict]:
    """Return list of devices using this credential profile."""
    # Verify profile exists and belongs to tenant
    await _get_profile_or_404(db, tenant_id, profile_id)

    result = await db.execute(
        select(
            Device.id,
            Device.hostname,
            Device.ip_address,
            Device.status,
        ).where(_uses_profile(tenant_id, profile_id))
    )
    return [
        {
            "id": str(row.id),
            "hostname": row.hostname,
            "ip_address": row.ip_address,
            "status": row.status,
        }
        for row in result
    ]
