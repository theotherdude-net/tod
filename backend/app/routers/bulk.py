"""Owner-only bulk review and control."""

import json
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db, set_tenant_context
from app.middleware.rate_limit import limiter
from app.middleware.rbac import require_human, require_min_role
from app.middleware.tenant_context import CurrentUser
from app.services import bulk
from app.services.audit_service import log_action
from app.services.crypto import encrypt_data_transit, decrypt_data_transit


async def owner(
    tenant_id: UUID, user: CurrentUser = Depends(require_human), db: AsyncSession = Depends(get_db)
):
    if not user.is_super_admin and user.tenant_id != tenant_id:
        raise HTTPException(403, "Organization unavailable")
    await set_tenant_context(db, str(tenant_id))
    return dict(t=tenant_id, u=user.user_id)


router = APIRouter(
    prefix="/tenants/{tenant_id}/bulk",
    tags=["bulk"],
    dependencies=[Depends(require_min_role("operator"))],
)


class Targets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[UUID] = Field(min_length=1, max_length=1000)


class Plan(Targets):
    command: str = Field(default="", max_length=2048)
    path: str = Field(default="", max_length=64)
    properties: dict[str, str] = Field(default_factory=dict, max_length=12)


@router.post("/impact")
async def impact(body: Targets, scope=Depends(owner), db: AsyncSession = Depends(get_db)):
    return (await bulk.inventory(db, scope["t"], body.ids))[1]


@router.post("")
@limiter.limit("10/minute")
async def create(
    request: Request, body: Plan, scope=Depends(owner), db: AsyncSession = Depends(get_db)
):
    plan = body.model_dump(exclude={"ids"})
    command = plan["command"] = body.command.strip()
    if len(set(body.ids)) != len(body.ids) or len(body.ids) > 200:
        raise HTTPException(422, "Choose up to 200 distinct devices")
    if (
        bool(command) == bool(body.path or body.properties)
        or (not command and not body.properties)
        or any(len(v) > 512 for v in body.properties.values())
    ):
        raise HTTPException(422, "Invalid plan")
    bulk.validate(plan)
    devices, impact = await bulk.inventory(db, scope["t"], body.ids)
    run = uuid4()
    payload = await encrypt_data_transit(json.dumps(plan), str(scope["t"]))
    await db.execute(
        text("""INSERT INTO bulk_runs(id,tenant_id,user_id,kind,payload,impact,state)
        VALUES(:id,:t,:u,:kind,:payload,CAST(:impact AS jsonb),:state)"""),
        dict(
            scope,
            id=run,
            kind="command" if command else "config",
            payload=payload,
            impact=json.dumps(impact),
            state="ready" if command else "preview",
        ),
    )
    await db.execute(
        text("""INSERT INTO bulk_steps(tenant_id,run_id,position,device_id,hostname,state)
        VALUES(:t,:id,:p,:d,:name,:state)"""),
        [
            dict(
                scope,
                id=run,
                p=i,
                d=d.id,
                name=d.hostname,
                state=("pending" if command else "waiting") if d.status == "online" else "offline",
            )
            for i, d in enumerate(devices)
        ],
    )
    return {"id": run}


@router.get("")
async def history(
    kind: Literal["command", "config"], scope=Depends(owner), db: AsyncSession = Depends(get_db)
):
    return (
        (
            await db.execute(
                text("""SELECT id,state,created_at FROM bulk_runs
        WHERE tenant_id=:t AND user_id=:u AND kind=:k
        ORDER BY (state IN ('running','queued','paused','stopping','reading','preview')) DESC,created_at DESC LIMIT 25"""),
                dict(scope, k=kind),
            )
        )
        .mappings()
        .all()
    )


async def owned(db, scope, run_id, lock=False):
    query = "SELECT * FROM bulk_runs WHERE tenant_id=:t AND user_id=:u AND id=:id"
    row = (
        await db.execute(text(query + (" FOR UPDATE" if lock else "")), dict(scope, id=run_id))
    ).first()
    if not row:
        raise HTTPException(404, "Run unavailable")
    return row


@router.get("/{run_id}")
async def detail(run_id: UUID, scope=Depends(owner), db: AsyncSession = Depends(get_db)):
    run = await owned(db, scope, run_id)
    steps = (
        await db.execute(
            text("""SELECT device_id,hostname,state,evidence FROM bulk_steps
        WHERE tenant_id=:t AND run_id=:id ORDER BY position"""),
            dict(scope, id=run_id),
        )
    ).all()

    async def read(value):
        return json.loads(await decrypt_data_transit(value, str(scope["t"])))

    # Avoid a separate Transit round trip for each target on every progress poll.
    show_evidence = run.kind == "config" and run.state not in (
        "preview",
        "reading",
        "queued",
        "running",
        "stopping",
        "pausing",
    )
    return dict(
        id=run.id,
        kind=run.kind,
        state=run.state,
        impact=run.impact,
        plan=await read(run.payload),
        steps=[
            dict(
                id=s.device_id,
                name=s.hostname,
                state=s.state,
                evidence=await read(s.evidence) if s.evidence and show_evidence else None,
            )
            for s in steps
        ],
    )


@router.get("/{run_id}/output/{device_id}")
async def output(
    run_id: UUID, device_id: UUID, scope=Depends(owner), db: AsyncSession = Depends(get_db)
):
    await owned(db, scope, run_id)
    value = await db.scalar(
        text("""SELECT evidence FROM bulk_steps WHERE run_id=:id
        AND tenant_id=:t AND device_id=:d AND state IN ('success','unknown')"""),
        dict(scope, id=run_id, d=device_id),
    )
    if not value:
        raise HTTPException(404, "Output unavailable")
    return json.loads(await decrypt_data_transit(value, str(scope["t"])))


@router.post("/{run_id}/{action}")
async def control(
    run_id: UUID,
    action: Literal["start", "resume", "pause", "cancel"],
    count: int = 0,
    scope=Depends(owner),
    db: AsyncSession = Depends(get_db),
):
    run = await owned(db, scope, run_id, True)
    if action == "pause":
        if run.state not in ("queued", "running"):
            raise HTTPException(409, "Run is not active")
        state = "pausing" if run.state == "running" else "paused"
    elif action == "cancel":
        if run.state not in ("ready", "preview", "reading", "paused", "queued", "running"):
            raise HTTPException(409, "Run already stopped")
        await db.execute(
            text(
                "UPDATE bulk_steps SET state='cancelled' WHERE tenant_id=:t AND run_id=:id AND state IN ('waiting','pending')"
            ),
            dict(scope, id=run_id),
        )
        state = "stopping" if run.state in ("running", "reading") else "cancelled"
    else:
        if run.state != ("ready" if action == "start" else "paused"):
            raise HTTPException(409, "Run has changed")
        steps = (
            await db.execute(
                text("""SELECT device_id,state FROM bulk_steps WHERE tenant_id=:t AND run_id=:id
            ORDER BY position"""),
                dict(scope, id=run_id),
            )
        ).all()
        if not count or count != sum(s.state == "pending" for s in steps):
            raise HTTPException(409, "Confirm the remaining device count")
        _, impact = await bulk.inventory(db, scope["t"], [s.device_id for s in steps])
        if impact != run.impact:
            raise HTTPException(409, "Dependencies changed. Prepare a new run.")
        state = "queued"
    await db.execute(
        text("UPDATE bulk_runs SET state=:s,updated_at=now() WHERE id=:id AND tenant_id=:t"),
        dict(scope, id=run_id, s=state),
    )
    await log_action(
        db,
        scope["t"],
        scope["u"],
        "bulk_" + action,
        resource_type="bulk",
        resource_id=str(run_id),
        transactional=True,
    )
    return dict(state=state)
