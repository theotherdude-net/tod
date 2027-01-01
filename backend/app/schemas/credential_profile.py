"""Pydantic schemas for CredentialProfile endpoints."""

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from .profile_name import validate_profile_name

VALID_CREDENTIAL_TYPES = ("routeros", "snmp_v1", "snmp_v2c", "snmp_v3", "ssh_key")
VALID_SECURITY_LEVELS = ("no_auth_no_priv", "auth_no_priv", "auth_priv")
VALID_AUTH_PROTOCOLS = ("SHA256", "SHA384", "SHA512")
VALID_PRIV_PROTOCOLS = ("AES128", "AES256")


class CredentialProfileCreate(BaseModel):
    """Schema for creating a credential profile."""

    name: str
    description: Optional[str] = None
    credential_type: str

    # RouterOS credential fields
    username: Optional[str] = None
    password: Optional[str] = None

    # SSH key credential fields.
    # Both are SecretStr so an accidental repr() or log interpolation prints
    # "**********" rather than the value. The passphrase is used once at upload
    # to decrypt the key and is never persisted.
    private_key: Optional[SecretStr] = Field(None, max_length=65536)
    key_passphrase: Optional[SecretStr] = None

    # SNMP v1/v2c credential fields
    community: Optional[str] = None

    # SNMP v3 credential fields
    security_level: Optional[str] = None
    auth_protocol: Optional[str] = None
    auth_passphrase: Optional[str] = None
    priv_protocol: Optional[str] = None
    priv_passphrase: Optional[str] = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        return validate_profile_name(v)

    @field_validator("credential_type")
    @classmethod
    def validate_credential_type(cls, v: str) -> str:
        if v not in VALID_CREDENTIAL_TYPES:
            raise ValueError(f"credential_type must be one of: {', '.join(VALID_CREDENTIAL_TYPES)}")
        return v

    @model_validator(mode="after")
    def validate_credentials(self) -> "CredentialProfileCreate":
        _validate_credentials(self, creating=True)
        return self


class CredentialProfileUpdate(BaseModel):
    """Schema for updating a credential profile. All fields optional."""

    name: Optional[str] = None
    description: Optional[str] = None
    credential_type: Optional[str] = None

    # RouterOS credential fields
    username: Optional[str] = None
    password: Optional[str] = None

    # SSH key credential fields.
    # Both are SecretStr so an accidental repr() or log interpolation prints
    # "**********" rather than the value. The passphrase is used once at upload
    # to decrypt the key and is never persisted.
    private_key: Optional[SecretStr] = Field(None, max_length=65536)
    key_passphrase: Optional[SecretStr] = None

    # SNMP v1/v2c credential fields
    community: Optional[str] = None

    # SNMP v3 credential fields
    security_level: Optional[str] = None
    auth_protocol: Optional[str] = None
    auth_passphrase: Optional[str] = None
    priv_protocol: Optional[str] = None
    priv_passphrase: Optional[str] = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: Optional[str]) -> Optional[str]:
        return validate_profile_name(v) if v is not None else None

    @field_validator("credential_type")
    @classmethod
    def validate_credential_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if v not in VALID_CREDENTIAL_TYPES:
            raise ValueError(f"credential_type must be one of: {', '.join(VALID_CREDENTIAL_TYPES)}")
        return v

    @model_validator(mode="after")
    def validate_credentials(self) -> "CredentialProfileUpdate":
        # Partial updates without a type are merged with the stored profile by the service.
        if self.credential_type is not None:
            _validate_credentials(self, creating=False)
        return self


def _validate_credentials(
    profile: CredentialProfileCreate | CredentialProfileUpdate, *, creating: bool
) -> None:
    ct = profile.credential_type
    if ct != "ssh_key" and (profile.private_key or profile.key_passphrase):
        raise ValueError("Private keys belong in an SSH key credential.")
    if ct in ("snmp_v1", "snmp_v2c"):
        if not profile.community:
            raise ValueError(f"community is required for {ct} credentials")
        return
    if not profile.username:
        raise ValueError(f"username is required for {ct} credentials")
    if ct == "routeros" and not profile.password:
        raise ValueError("password is required for routeros credentials")
    if ct == "ssh_key" and not profile.private_key:
        raise ValueError("private_key is required for ssh_key credentials")
    if ct == "snmp_v3":
        _validate_snmp_v3(profile, creating=creating)


def _validate_snmp_v3(
    profile: CredentialProfileCreate | CredentialProfileUpdate, *, creating: bool
) -> None:
    level = profile.security_level
    if not level:
        raise ValueError("security_level is required for snmp_v3 credentials")
    if level not in VALID_SECURITY_LEVELS:
        raise ValueError(f"security_level must be one of: {', '.join(VALID_SECURITY_LEVELS)}")
    if level == "no_auth_no_priv":
        return

    # Preserve the distinct create and update API messages.
    auth = "when security_level includes authentication" if creating else "for this security_level"
    if not profile.auth_protocol:
        raise ValueError(f"auth_protocol is required {auth}")
    if profile.auth_protocol not in VALID_AUTH_PROTOCOLS:
        raise ValueError(f"auth_protocol must be one of: {', '.join(VALID_AUTH_PROTOCOLS)}")
    if not profile.auth_passphrase:
        raise ValueError(f"auth_passphrase is required {auth}")
    if level == "auth_priv":
        privacy = "when security_level is auth_priv" if creating else "for auth_priv"
        if not profile.priv_protocol:
            raise ValueError(f"priv_protocol is required {privacy}")
        if profile.priv_protocol not in VALID_PRIV_PROTOCOLS:
            raise ValueError(f"priv_protocol must be one of: {', '.join(VALID_PRIV_PROTOCOLS)}")
        if not profile.priv_passphrase:
            raise ValueError(f"priv_passphrase is required {privacy}")


class CredentialProfileResponse(BaseModel):
    """Credential profile response schema. NEVER includes credential fields."""

    id: uuid.UUID
    name: str
    description: Optional[str] = None
    credential_type: str
    # Non-secret; lets an operator identify which key is stored without it
    # ever being readable back.
    ssh_public_key_fingerprint: Optional[str] = None
    device_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CredentialProfileListResponse(BaseModel):
    """List of credential profiles."""

    profiles: list[CredentialProfileResponse]
