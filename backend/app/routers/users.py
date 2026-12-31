"""
User management endpoints (scoped to tenant).

GET    /api/tenants/{tenant_id}/users       — list users in tenant
POST   /api/tenants/{tenant_id}/users       — create user in tenant
GET    /api/tenants/{tenant_id}/users/{id}  — get user detail
PUT    /api/tenants/{tenant_id}/users/{id}  — update user
DELETE /api/tenants/{tenant_id}/users/{id}  — deactivate user
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.middleware.rate_limit import limiter

from app.database import get_admin_db
from app.middleware.rbac import require_tenant_admin_or_above
from app.middleware.tenant_context import CurrentUser
from app.models.audit_log import AuditLog
from app.services import client_it
from app.services.audit_service import log_action
from app.models.tenant import Tenant
from app.models.user import User
from app.schemas.user import UserCreate, UserResponse, UserUpdate
from app.services.auth import get_redis, hash_password, revoke_user_tokens

router = APIRouter(prefix="/tenants", tags=["users"])


async def _validate_client(db, user, admit):
    if not user.client_it:
        return
    if user.role not in ("viewer", "operator") or not user.name.strip() or not user.tenant_id.int:
        raise HTTPException(
            422, "Client IT requires a named viewer or operator in a customer organization."
        )
    if admit:
        await client_it.guard(db, admission=user.tenant_id)


def _audit_client(db, user, actor):
    db.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=actor.user_id,
            action="user.client_it",
            resource_type="user",
            resource_id=str(user.id),
            details={"client_it": user.client_it, "active": user.is_active, "role": user.role},
        )
    )


async def _audit_user(db, user, actor, change, **details):
    """Who gave or took away whose access. Written with the change itself."""
    await log_action(
        db,
        user.tenant_id,
        actor.user_id,
        f"user_{change}",
        resource_type="user",
        resource_id=str(user.id),
        details={"email": user.email, "role": user.role, "active": user.is_active, **details},
        transactional=True,
    )


def _protect_super_admin(user, actor):
    if user.role == "super_admin" and not actor.is_super_admin:
        raise HTTPException(403, "Only a super admin can change a super admin.")


async def _check_tenant_access(
    tenant_id: uuid.UUID,
    current_user: CurrentUser,
    db: AsyncSession,
) -> Tenant:
    """
    Verify the tenant exists and the current user has access to it.

    super_admin can access any tenant.
    tenant_admin can only access their own tenant.
    """
    if not current_user.is_super_admin and current_user.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied to this tenant",
        )

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found",
        )

    return tenant


@router.get("/{tenant_id}/users", response_model=list[UserResponse], summary="List users in tenant")
async def list_users(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_admin_db),
) -> list[UserResponse]:
    """
    List users in a tenant.
    - super_admin: can list users in any tenant
    - tenant_admin: can only list users in their own tenant
    """
    await _check_tenant_access(tenant_id, current_user, db)

    result = await db.execute(select(User).where(User.tenant_id == tenant_id).order_by(User.name))
    users = result.scalars().all()

    return [UserResponse.model_validate(user) for user in users]


@router.get("/{tenant_id}/users/client-it", summary="Named IT seats for this customer")
async def client_seats(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_admin_db),
):
    await _check_tenant_access(tenant_id, current_user, db)
    return await client_it.guard(db, inspect_org=tenant_id)


@router.post(
    "/{tenant_id}/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a user in tenant",
)
@limiter.limit("20/minute")
async def create_user(
    request: Request,
    tenant_id: uuid.UUID,
    data: UserCreate,
    current_user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_admin_db),
) -> UserResponse:
    """
    Create a user within a tenant.

    - super_admin: can create users in any tenant
    - tenant_admin: can only create users in their own tenant
    - No email invitation flow — admin creates accounts with temporary passwords
    """
    await _check_tenant_access(tenant_id, current_user, db)

    # Check email uniqueness (global, not per-tenant)
    existing = await db.execute(select(User).where(User.email == data.email.lower()))
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )

    user = User(
        client_it=data.client_it,
        email=data.email.lower(),
        hashed_password=hash_password(data.password),
        name=data.name,
        role=data.role.value,
        tenant_id=tenant_id,
        is_active=True,
        must_upgrade_auth=True,
    )
    explicit = "client_it" in data.model_fields_set
    if not user.client_it and (not current_user.is_super_admin or not explicit):
        await client_it.guard(db, internal=tenant_id, explicit=explicit)
    await _validate_client(db, user, True)
    db.add(user)
    await db.flush()
    if user.client_it:
        _audit_client(db, user, current_user)
    await _audit_user(db, user, current_user, "created")
    await db.commit()
    await db.refresh(user)

    return UserResponse.model_validate(user)


@router.get("/{tenant_id}/users/{user_id}", response_model=UserResponse, summary="Get user detail")
async def get_user(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_admin_db),
) -> UserResponse:
    """Get user detail."""
    await _check_tenant_access(tenant_id, current_user, db)

    result = await db.execute(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return UserResponse.model_validate(user)


@router.put("/{tenant_id}/users/{user_id}", response_model=UserResponse, summary="Update a user")
@limiter.limit("20/minute")
async def update_user(
    request: Request,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    data: UserUpdate,
    current_user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_admin_db),
) -> UserResponse:
    """
    Update user attributes (name, role, is_active).
    Role assignment is editable by admins.
    """
    await _check_tenant_access(tenant_id, current_user, db)

    result = await db.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant_id).with_for_update()
    )
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    _protect_super_admin(user, current_user)
    prior = (user.role, user.is_active, user.client_it)
    prior_name = user.name
    if data.client_it is not None and data.client_it != user.client_it:
        if (
            not current_user.is_super_admin
            or user.id == current_user.user_id
            or user.role == "super_admin"
        ):
            raise HTTPException(403, "Only a super admin can reclassify an organization user.")
        user.client_it = data.client_it
    if data.name is not None:
        user.name = data.name

    role = data.role.value if data.role is not None else user.role
    active = data.is_active if data.is_active is not None else user.is_active
    if user.id == current_user.user_id and (role, active) != prior[:2]:
        raise HTTPException(400, "Ask another administrator to change your own access.")

    if data.role is not None:
        user.role = data.role.value

    if data.is_active is not None:
        user.is_active = data.is_active

    with db.no_autoflush:
        await _validate_client(db, user, user.is_active and not (prior[1] and prior[2]))
    if prior != (user.role, user.is_active, user.client_it):
        if prior[2] or user.client_it:
            _audit_client(db, user, current_user)
        await db.flush()
        await revoke_user_tokens(await get_redis(), str(user.id))
    if prior != (user.role, user.is_active, user.client_it) or prior_name != user.name:
        await _audit_user(
            db, user, current_user, "updated", role_before=prior[0], active_before=prior[1]
        )
    await db.commit()
    await db.refresh(user)

    return UserResponse.model_validate(user)


@router.delete(
    "/{tenant_id}/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deactivate a user",
)
@limiter.limit("5/minute")
async def deactivate_user(
    request: Request,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_admin_db),
) -> None:
    """
    Deactivate a user (soft delete — sets is_active=False).
    This preserves audit trail while preventing login.
    """
    await _check_tenant_access(tenant_id, current_user, db)

    result = await db.execute(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    _protect_super_admin(user, current_user)
    # Prevent self-deactivation
    if user.id == current_user.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate your own account",
        )

    user.is_active = False
    if user.client_it:
        _audit_client(db, user, current_user)
    await db.flush()  # Hold the row lock through revocation, as on the PUT path.
    await revoke_user_tokens(await get_redis(), str(user.id))
    await _audit_user(db, user, current_user, "deactivated")
    await db.commit()
