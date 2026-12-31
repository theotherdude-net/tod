"""Pairing codes identify a request. Only the initiating phone holds its secret."""

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.mfa import FactorAnswer

Code = Annotated[str, Field(pattern="^[A-HJ-NP-Z2-9]{8}$", max_length=8)]


class PhoneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Code
    phone_secret: str = Field(pattern="^[A-Za-z0-9_-]{43}$", max_length=43, repr=False)


class PhoneStart(PhoneRequest):
    expires_in: int


class PhoneStatus(BaseModel):
    state: Literal["waiting", "approved"]
    email: str | None = Field(default=None, exclude_if=lambda v: v is None)


class PhoneApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Code
    account_id: uuid.UUID
    reauth_token: str | None = Field(default=None, min_length=32, max_length=128, repr=False)
    answer: FactorAnswer | None = None

    @model_validator(mode="after")
    def single_proof(self):
        if self.reauth_token and self.answer:
            raise ValueError("Choose one verification method.")
        return self
