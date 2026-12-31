"""Tenant request/response schemas."""

import uuid
from datetime import datetime
from typing import Annotated, Optional

from pydantic import BaseModel, StringConstraints

OrganizationName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]


class TenantCreate(BaseModel):
    name: OrganizationName
    description: Optional[str] = None
    contact_email: Optional[str] = None


class TenantUpdate(BaseModel):
    name: Optional[OrganizationName] = None
    description: Optional[str] = None
    contact_email: Optional[str] = None


class TenantResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: Optional[str] = None
    contact_email: Optional[str] = None
    user_count: int = 0
    device_count: int = 0
    created_at: datetime

    model_config = {"from_attributes": True}
