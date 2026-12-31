"""
Config template CRUD, preview, and push API endpoints.

All routes are tenant-scoped under:
    /api/tenants/{tenant_id}/templates/

Provides:
    - GET    /templates              -- list templates (optional tag filter)
    - POST   /templates              -- create a template
    - GET    /templates/{id}         -- get single template
    - PUT    /templates/{id}         -- update a template
    - DELETE /templates/{id}         -- delete a template
    - POST   /templates/{id}/preview -- preview rendered template for a device
    - POST   /templates/{id}/push    -- push template to devices (sequential rollout)
    - GET    /templates/push-status/{rollout_id} -- poll push progress

RLS is enforced via get_db() (app_user engine with tenant context).
RBAC: viewer = read (GET/preview); operator and above = write (POST/PUT/DELETE/push).
"""

import asyncio
import logging
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.middleware.rate_limit import limiter
from app.middleware.rbac import require_min_role, require_scope
from app.middleware.tenant_context import _check_device_tenant_access as _check_tenant_access
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.models.config_template import ConfigTemplate, ConfigTemplateTag, TemplatePushJob
from app.models.device import Device
from app.services import template_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["templates"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _serialize_template(template: ConfigTemplate, include_content: bool = False) -> dict:
    """Serialize a ConfigTemplate to a response dict."""
    result: dict[str, Any] = {
        "id": str(template.id),
        "name": template.name,
        "description": template.description,
        "tags": [tag.name for tag in template.tags],
        "variable_count": len(template.variables) if template.variables else 0,
        "created_at": template.created_at.isoformat(),
        "updated_at": template.updated_at.isoformat(),
    }
    if include_content:
        result["content"] = template.content
        result["variables"] = template.variables or []
    return result


# ---------------------------------------------------------------------------
# Request/Response schemas
# ---------------------------------------------------------------------------


class VariableDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    type: str = "string"  # string | ip | integer | boolean | subnet
    default: Optional[str] = None
    description: Optional[str] = None


class TemplateCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: Optional[str] = None
    content: str = Field(max_length=template_service.MAX_TEMPLATE_BYTES)
    variables: list[VariableDef] = []
    tags: list[str] = []


class TemplateUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: Optional[str] = None
    content: str = Field(max_length=template_service.MAX_TEMPLATE_BYTES)
    variables: list[VariableDef] = []
    tags: list[str] = []


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str
    variables: dict[str, str] = {}


class PushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_ids: list[str]
    variables: dict[str, str] = {}


# ---------------------------------------------------------------------------
# CRUD endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/templates",
    summary="List config templates",
    dependencies=[require_scope("config:read")],
)
async def list_templates(
    tenant_id: uuid.UUID,
    tag: Optional[str] = Query(None, description="Filter by tag name"),
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List all config templates for a tenant with optional tag filtering."""
    await _check_tenant_access(current_user, tenant_id, db)

    query = (
        select(ConfigTemplate)
        .options(selectinload(ConfigTemplate.tags))
        .where(ConfigTemplate.tenant_id == tenant_id)  # type: ignore[arg-type]
        .order_by(ConfigTemplate.updated_at.desc())
    )

    if tag:
        query = query.where(
            ConfigTemplate.id.in_(  # type: ignore[attr-defined]
                select(ConfigTemplateTag.template_id).where(
                    ConfigTemplateTag.name == tag,
                    ConfigTemplateTag.tenant_id == tenant_id,  # type: ignore[arg-type]
                )
            )
        )

    result = await db.execute(query)
    templates = result.scalars().all()

    return [_serialize_template(t) for t in templates]


@router.post(
    "/tenants/{tenant_id}/templates",
    summary="Create a config template",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_scope("config:write")],
)
@limiter.limit("20/minute")
async def create_template(
    request: Request,
    tenant_id: uuid.UUID,
    body: TemplateCreateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("operator")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Create a new config template with Jinja2 content and variable definitions."""
    await _check_tenant_access(current_user, tenant_id, db)

    # Auto-extract variables from content for comparison
    detected = template_service.extract_variables(body.content)
    provided_names = {v.name for v in body.variables}
    unmatched = set(detected) - provided_names
    if unmatched:
        logger.warning(
            "Template '%s' has undeclared variables: %s",
            body.name,
            unmatched,
        )

    # Create template
    template = ConfigTemplate(
        tenant_id=tenant_id,
        name=body.name,
        description=body.description,
        content=body.content,
        variables=[v.model_dump() for v in body.variables],
    )
    db.add(template)
    await db.flush()  # Get the generated ID

    # Create tags
    for tag_name in body.tags:
        tag = ConfigTemplateTag(
            tenant_id=tenant_id,
            name=tag_name,
            template_id=template.id,
        )
        db.add(tag)

    await db.flush()

    # Re-query with tags loaded
    result = await db.execute(
        select(ConfigTemplate)
        .options(selectinload(ConfigTemplate.tags))
        .where(ConfigTemplate.id == template.id)  # type: ignore[arg-type]
    )
    template = result.scalar_one()

    return _serialize_template(template, include_content=True)


@router.get(
    "/tenants/{tenant_id}/templates/push-status",
    dependencies=[require_scope("config:read")],
)
async def recent_pushes(
    tenant_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Summaries only. Rendered configurations stay out of the history list."""
    await _check_tenant_access(current_user, tenant_id, db)
    job = TemplatePushJob
    started = func.min(job.created_at)
    waiting = func.count().filter(job.status.in_(("pushing", "pending", "paused")))
    rows = await db.execute(
        select(job.rollout_id, ConfigTemplate.name, started, func.count(), waiting)
        .outerjoin(
            ConfigTemplate,
            (job.template_id == ConfigTemplate.id) & (ConfigTemplate.tenant_id == tenant_id),
        )
        .where(job.tenant_id == tenant_id, job.rollout_id.is_not(None))
        .group_by(job.rollout_id, ConfigTemplate.name)
        .order_by((waiting > 0).desc(), started.desc(), job.rollout_id)
        .limit(50)
    )
    return [
        {
            "id": str(rid),
            "name": name,
            "created_at": created.isoformat(),
            "total": total,
            "remaining": remaining,
        }
        for rid, name, created, total, remaining in rows
    ]


@router.get(
    "/tenants/{tenant_id}/templates/{template_id}",
    summary="Get a single config template",
    dependencies=[require_scope("config:read")],
)
async def get_template(
    tenant_id: uuid.UUID,
    template_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Get a config template with full content, variables, and tags."""
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        select(ConfigTemplate)
        .options(selectinload(ConfigTemplate.tags))
        .where(
            ConfigTemplate.id == template_id,  # type: ignore[arg-type]
            ConfigTemplate.tenant_id == tenant_id,  # type: ignore[arg-type]
        )
    )
    template = result.scalar_one_or_none()

    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template {template_id} not found",
        )

    return _serialize_template(template, include_content=True)


@router.put(
    "/tenants/{tenant_id}/templates/{template_id}",
    summary="Update a config template",
    dependencies=[require_scope("config:write")],
)
@limiter.limit("20/minute")
async def update_template(
    request: Request,
    tenant_id: uuid.UUID,
    template_id: uuid.UUID,
    body: TemplateUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("operator")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Update an existing config template."""
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        select(ConfigTemplate)
        .options(selectinload(ConfigTemplate.tags))
        .where(
            ConfigTemplate.id == template_id,  # type: ignore[arg-type]
            ConfigTemplate.tenant_id == tenant_id,  # type: ignore[arg-type]
        )
    )
    template = result.scalar_one_or_none()

    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template {template_id} not found",
        )

    # Update fields
    template.name = body.name
    template.description = body.description
    template.content = body.content
    template.variables = [v.model_dump() for v in body.variables]

    # Replace tags: delete old, create new
    await db.execute(
        delete(ConfigTemplateTag).where(
            ConfigTemplateTag.template_id == template_id  # type: ignore[arg-type]
        )
    )
    for tag_name in body.tags:
        tag = ConfigTemplateTag(
            tenant_id=tenant_id,
            name=tag_name,
            template_id=template.id,
        )
        db.add(tag)

    await db.flush()

    # Re-query with fresh tags
    result = await db.execute(
        select(ConfigTemplate)
        .execution_options(populate_existing=True)
        .options(selectinload(ConfigTemplate.tags))
        .where(ConfigTemplate.id == template.id)  # type: ignore[arg-type]
    )
    template = result.scalar_one()

    return _serialize_template(template, include_content=True)


@router.delete(
    "/tenants/{tenant_id}/templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a config template",
    dependencies=[require_scope("config:write")],
)
@limiter.limit("5/minute")
async def delete_template(
    request: Request,
    tenant_id: uuid.UUID,
    template_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("operator")),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a config template. Tags are cascade-deleted. Push jobs are SET NULL."""
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        select(ConfigTemplate).where(
            ConfigTemplate.id == template_id,  # type: ignore[arg-type]
            ConfigTemplate.tenant_id == tenant_id,  # type: ignore[arg-type]
        )
    )
    template = result.scalar_one_or_none()

    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template {template_id} not found",
        )

    await db.delete(template)


# ---------------------------------------------------------------------------
# Preview & Push endpoints
# ---------------------------------------------------------------------------


async def _load_template(
    db: AsyncSession, tenant_id: uuid.UUID, template_id: uuid.UUID
) -> ConfigTemplate:
    result = await db.execute(
        select(ConfigTemplate).where(
            ConfigTemplate.id == template_id,  # type: ignore[arg-type]
            ConfigTemplate.tenant_id == tenant_id,  # type: ignore[arg-type]
        )
    )
    template = result.scalar_one_or_none()
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template {template_id} not found",
        )
    return template


def _prepare_variables(template: ConfigTemplate, variables: dict[str, str]) -> None:
    """Apply defaults in place and validate caller-supplied overrides."""
    for definition in template.variables or ():
        name = definition.get("name", "")
        value = variables.get(name)
        if value is None:
            default = definition.get("default")
            if default is not None:
                variables[name] = default
            continue
        error = template_service.validate_variable(name, value, definition.get("type", "string"))
        if error:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=error)


async def _render_device(
    template: ConfigTemplate, device: Device, variables: dict[str, str]
) -> str:
    return await template_service.render_template_bounded(
        template.content,
        {"hostname": device.hostname, "ip_address": device.ip_address, "model": device.model},
        variables,
        [v["name"] for v in template.variables or () if v.get("type") == "boolean"],
    )


@router.post(
    "/tenants/{tenant_id}/templates/{template_id}/preview",
    summary="Preview template rendered for a specific device",
    dependencies=[require_scope("config:read")],
)
async def preview_template(
    tenant_id: uuid.UUID,
    template_id: uuid.UUID,
    body: PreviewRequest,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Render a template with device context and custom variables for preview."""
    await _check_tenant_access(current_user, tenant_id, db)

    template = await _load_template(db, tenant_id, template_id)

    # Load device
    result = await db.execute(
        select(Device).where(Device.id == body.device_id)  # type: ignore[arg-type]
    )
    device = result.scalar_one_or_none()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {body.device_id} not found",
        )

    _prepare_variables(template, body.variables)

    # Render
    try:
        rendered = await _render_device(template, device, body.variables)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Template rendering failed: {exc}",
        )

    return {
        "rendered": rendered,
        "device_hostname": device.hostname,
    }


@router.post(
    "/tenants/{tenant_id}/templates/{template_id}/push",
    summary="Push template to devices (sequential rollout with panic-revert)",
    dependencies=[require_scope("config:write")],
)
@limiter.limit("5/minute")
async def push_template(
    request: Request,
    tenant_id: uuid.UUID,
    template_id: uuid.UUID,
    body: PushRequest,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("operator")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Start a template push to one or more devices.

    Creates push jobs for each device and starts a background sequential rollout.
    Returns the rollout_id for status polling.
    """
    await _check_tenant_access(current_user, tenant_id, db)

    template = await _load_template(db, tenant_id, template_id)

    if not body.device_ids or len(set(body.device_ids)) != len(body.device_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide distinct device IDs for this push",
        )

    _prepare_variables(template, body.variables)

    rollout_id = uuid.uuid4()
    jobs_created = []

    for device_id_str in body.device_ids:
        # Load device to render template per-device
        result = await db.execute(
            select(Device).where(Device.id == device_id_str)  # type: ignore[arg-type]
        )
        device = result.scalar_one_or_none()
        if device is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Device {device_id_str} not found",
            )

        if device.tenant_id != tenant_id or device.device_type != "routeros":
            raise HTTPException(
                status_code=422, detail="Select RouterOS devices in this organization"
            )
        # Render template with this device's context
        try:
            rendered = await _render_device(template, device, body.variables)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Template rendering failed for device {device.hostname}: {exc}",
            )

        # Create push job
        job = TemplatePushJob(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            template_id=template_id,
            device_id=device.id,
            rollout_id=rollout_id,
            rendered_content=rendered,
            status="pending",
        )
        db.add(job)
        jobs_created.append(
            {
                "job_id": str(job.id),
                "device_id": str(device.id),
                "device_hostname": device.hostname,
            }
        )

    # The rollout reader runs in a separate session and cannot see a flush.
    await db.commit()

    # Start background push task
    asyncio.create_task(template_service.push_to_devices(str(rollout_id)))

    return {
        "rollout_id": str(rollout_id),
        "jobs": jobs_created,
    }


@router.get(
    "/tenants/{tenant_id}/templates/push-status/{rollout_id}",
    summary="Poll push progress for a rollout",
    dependencies=[require_scope("config:read")],
)
async def push_status(
    tenant_id: uuid.UUID,
    rollout_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return all push job statuses for a rollout with device hostnames."""
    await _check_tenant_access(current_user, tenant_id, db)

    result = await db.execute(
        select(TemplatePushJob, Device.hostname)
        .join(Device, TemplatePushJob.device_id == Device.id)  # type: ignore[arg-type]
        .where(
            TemplatePushJob.rollout_id == rollout_id,  # type: ignore[arg-type]
            TemplatePushJob.tenant_id == tenant_id,  # type: ignore[arg-type]
        )
        .order_by(TemplatePushJob.created_at.asc(), TemplatePushJob.id)
    )
    rows = result.all()

    jobs = []
    for job, hostname in rows:
        jobs.append(
            {
                "device_id": str(job.device_id),
                "hostname": hostname,
                "status": job.status,
                "error_message": job.error_message,
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            }
        )

    return {
        "rollout_id": str(rollout_id),
        "jobs": jobs,
    }


@router.post(
    "/tenants/{tenant_id}/templates/push-status/{rollout_id}/{action}",
    dependencies=[require_scope("config:write")],
)
async def control_push(
    tenant_id: uuid.UUID,
    rollout_id: uuid.UUID,
    action: Literal["pause", "resume", "abort"],
    current_user: CurrentUser = Depends(get_current_user),
    _role: CurrentUser = Depends(require_min_role("operator")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Change only jobs that have not contacted a device."""
    await _check_tenant_access(current_user, tenant_id, db)
    rows = await db.execute(
        select(TemplatePushJob)
        .where(TemplatePushJob.tenant_id == tenant_id, TemplatePushJob.rollout_id == rollout_id)
        .order_by(TemplatePushJob.id)
        .with_for_update()
    )
    jobs = rows.scalars().all()
    if not jobs:
        raise HTTPException(status_code=404, detail="Rollout not found")
    if action == "resume" and any(job.status in ("pending", "pushing") for job in jobs):
        raise HTTPException(status_code=409, detail="Wait for the current device to finish")
    source = {"pause": {"pending"}, "resume": {"paused"}, "abort": {"paused", "pending"}}
    target = {"pause": "paused", "resume": "pending", "abort": "aborted"}[action]
    changed = [job for job in jobs if job.status in source[action]]
    if not changed:
        raise HTTPException(status_code=409, detail="No eligible jobs remain")
    for job in changed:
        job.status = target
        if action == "resume":
            job.heartbeat = func.now()
    await db.commit()
    if action == "resume":
        asyncio.create_task(template_service.push_to_devices(str(rollout_id)))
    return {"status": target, "count": len(changed)}


@router.get("/tenants/{tenant_id}/templates/push-status/{rollout_id}/diff/{device_id}")
async def push_diff(
    tenant_id: uuid.UUID,
    rollout_id: uuid.UUID,
    device_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_min_role("operator")),
    db: AsyncSession = Depends(get_db),
):
    from app.services.crypto import decrypt_data_transit

    await _check_tenant_access(current_user, tenant_id, db)
    job = TemplatePushJob
    value = await db.scalar(
        select(job.export_diff).where(
            job.tenant_id == tenant_id,
            job.rollout_id == rollout_id,
            job.device_id == device_id,
            job.status == "committed",
        )
    )
    if not value:
        raise HTTPException(404, "Comparison unavailable")
    return {"diff": await decrypt_data_transit(value, str(tenant_id))}
