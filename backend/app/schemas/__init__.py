"""Pydantic schemas for request/response validation."""

import email_validator

from app.schemas.auth import LoginRequest, TokenResponse, RefreshRequest, UserMeResponse
from app.schemas.tenant import TenantCreate, TenantResponse, TenantUpdate
from app.schemas.user import UserCreate, UserResponse, UserUpdate

# TOD often runs where people sign in as admin@company.local. The library refuses such names
# because they cannot receive Internet mail, which is no reason to refuse a sign-in.
email_validator.SPECIAL_USE_DOMAIN_NAMES.clear()

__all__ = [
    "LoginRequest",
    "TokenResponse",
    "RefreshRequest",
    "UserMeResponse",
    "TenantCreate",
    "TenantResponse",
    "TenantUpdate",
    "UserCreate",
    "UserResponse",
    "UserUpdate",
]
