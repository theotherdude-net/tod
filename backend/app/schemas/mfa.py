"""Browser passkey protocol. No public key or credential ID in the settings list."""

import json
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Policy = Literal["optional", "privileged", "everyone"]


class PasskeyInfo(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime


class FactorSettings(BaseModel):
    available: bool
    phone_origin: str | None
    policy: Policy
    required: bool
    can_set_policy: bool
    passkeys: list[PasskeyInfo]
    recovery_count: int


class FactorPrompt(BaseModel):
    challenge_id: str
    action: Literal["create", "replace", "verify"]
    options: dict
    can_recover: bool


class FactorPending(BaseModel):
    mfa: FactorPrompt
    server_proof: str | None = Field(default=None, exclude_if=lambda v: v is None)


class FactorChange(BaseModel):
    message: str
    recovery_codes: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)


class FactorManagement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["add", "remove", "codes", "policy"]
    reauth_token: str = Field(min_length=32, max_length=128)
    key_id: uuid.UUID | None = None
    policy: Policy | None = None

    @model_validator(mode="after")
    def check_action(self):
        if (self.action == "remove") != (self.key_id is not None) or (self.action == "policy") != (
            self.policy is not None
        ):
            raise ValueError("Choose a passkey or policy only for the corresponding action.")
        return self


class FactorAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str = Field(min_length=32, max_length=64, pattern=r"^[\w-]+$")
    credential: dict | None = None
    recovery_code: str | None = Field(
        default=None, min_length=32, max_length=48, pattern="^[0-9A-Fa-f-]+$"
    )
    name: str = Field(default="Passkey", min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def readable(cls, value: str) -> str:
        if not value.isprintable() or not value.strip():
            raise ValueError("Choose a readable passkey name.")
        return value.strip()

    @model_validator(mode="after")
    def check_answer(self):
        if (self.credential is None) == (self.recovery_code is None):
            raise ValueError("Provide a passkey response or one recovery code.")
        if self.credential is not None and len(json.dumps(self.credential)) > 32768:
            raise ValueError("Passkey response too large.")
        return self
