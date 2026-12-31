"""Remote agents can only append named observations to their own site."""

import asyncio
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, TypeAdapter, ConfigDict, AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.integrations.observations import read, save, scope
from app.middleware.rate_limit import limiter
from app.middleware.rbac import require_tenant_admin_or_above
from app.middleware.tenant_context import CurrentUser

router = APIRouter(tags=["remote checks"])
Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")]


class Agent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: UUID
    id: UUID
    site_id: UUID
    label: str = Field(min_length=1, max_length=100)
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    checks: list[Name] = Field(min_length=1, max_length=100)
    interval: int = Field(default=60, ge=30, le=3600)


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    at: AwareDatetime
    state: Literal["OK", "WARNING", "CRITICAL", "UNKNOWN"]
    output: str = Field(max_length=1024)
    perfdata: str = Field(max_length=2048)


def load_agents():
    if not settings.TOD_AGENTS_FILE:
        return []
    try:
        agents = TypeAdapter(list[Agent]).validate_json(Path(settings.TOD_AGENTS_FILE).read_bytes())
        if len({a.id for a in agents}) != len(agents) or len({a.digest for a in agents}) != len(
            agents
        ):
            raise ValueError
        return agents
    except (OSError, ValueError):
        raise HTTPException(503, "Check remote agent settings") from None


@router.post("/remote-checks/{agent_id}")
@limiter.limit("300/minute")
async def receive(request: Request, agent_id: UUID, db: AsyncSession = Depends(get_db)):
    agent = next((a for a in await asyncio.to_thread(load_agents) if a.id == agent_id), None)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if (
        not agent
        or scheme != "Agent"
        or len(token) < 32
        or not hmac.compare_digest(agent.digest, hashlib.sha256(token.encode()).hexdigest())
    ):
        raise HTTPException(401, "Invalid agent")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 65536:
            raise HTTPException(413, "Batch too large")
    try:
        results = TypeAdapter(
            Annotated[list[Result], Field(min_length=1, max_length=10)]
        ).validate_json(raw)
    except ValueError:
        raise HTTPException(422, "Invalid check results") from None
    now = datetime.now(UTC)
    for r in results:
        if (
            r.name not in agent.checks
            or r.at > now + timedelta(seconds=30)
            or "\x00" in r.output + r.perfdata
        ):
            raise HTTPException(422, "Unexpected check or time")
        if r.at >= now - timedelta(days=7):
            await save(
                db, scope(agent, "nagios"), r.at, {r.name: r.model_dump(exclude={"name", "at"})}
            )
    return {"received": len(results)}


@router.get("/tenants/{tenant_id}/remote-checks")
async def status(
    tenant_id: UUID,
    user: CurrentUser = Depends(require_tenant_admin_or_above),
    db: AsyncSession = Depends(get_db),
):
    if not user.is_super_admin and user.tenant_id != tenant_id:
        raise HTTPException(403, "Access denied")
    sites = []
    for agent in await asyncio.to_thread(load_agents):
        if agent.tenant_id == tenant_id:
            rows = await read(db, scope(agent, "nagios"))
            active = {r["subject"]: r for r in rows}
            checks = []
            for name in agent.checks:
                row = active.get(name)
                stale = not row or datetime.now(UTC) - row["observed_at"] > timedelta(
                    seconds=agent.interval * 3
                )
                checks.append(dict(name=name, stale=stale, last=row))
            sites.append(dict(id=agent.id, label=agent.label, checks=checks))
    return sites
