"""Store what the places that run checks report."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

import nats
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from app.config import settings

logger = logging.getLogger(__name__)

BATCH = 500
UNSTORABLE = {"note": "The detail could not be stored."}

# A result is for a moment near now. Older ones would be stored into expired days.
EARLY, LATE = timedelta(days=1), timedelta(minutes=5)


class Result(BaseModel):
    model_config = ConfigDict(extra="ignore")
    check_id: UUID
    at: datetime
    state: str = Field(pattern="^(ok|fail|error|unsupported)$")
    # Stored as real: a day in milliseconds is far beyond any timeout.
    latency_ms: float | None = Field(None, ge=0, le=86_400_000, allow_inf_nan=False)
    loss_pct: float | None = Field(None, ge=0, le=100, allow_inf_nan=False)
    detail: dict = {}


# A check takes results only from the places it names, while it is enabled.
# A passing result repeats its detail every run, so it is stored when it differs
# from the last one stored for that place. A result that is not ok always keeps its own.
_STORE = text("""
    WITH given AS (
        SELECT * FROM jsonb_to_recordset(CAST(:rows AS jsonb))
            AS g(check_id uuid,at timestamptz,state text,latency_ms real,loss_pct real,detail jsonb)
    ), new AS (
        INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state,latency_ms,loss_pct,detail)
        SELECT g.at,c.tenant_id,c.id,CAST(:vantage AS uuid),g.state,g.latency_ms,g.loss_pct,
            CASE WHEN g.state='ok' AND g.detail IS NOT DISTINCT FROM (
                SELECT r.detail FROM check_results r
                WHERE r.tenant_id=c.tenant_id AND r.check_id=c.id AND r.at<g.at AND r.detail<>'{}'
                  AND r.vantage_id IS NOT DISTINCT FROM CAST(:vantage AS uuid)
                ORDER BY r.at DESC LIMIT 1
            ) THEN '{}' ELSE g.detail END
        FROM given g JOIN checks c ON c.tenant_id=:tenant AND c.id=g.check_id AND c.enabled
            AND CASE WHEN CAST(:vantage AS uuid) IS NULL THEN c.from_server
                     ELSE CAST(:vantage AS uuid)=ANY(c.agents) END
        ON CONFLICT DO NOTHING RETURNING check_results.*
    ), used AS (
        INSERT INTO telemetry_usage AS u (tenant_id,source,day,rows,bytes)
        SELECT tenant_id,'check',(at AT TIME ZONE 'UTC')::date,count(*),sum(pg_column_size(new))
        FROM new GROUP BY 1,3
        ON CONFLICT (tenant_id,source,day)
        DO UPDATE SET rows=u.rows+excluded.rows,bytes=u.bytes+excluded.bytes
    )
    SELECT count(*) FROM new
""")


def _storable(value, depth=0) -> bool:
    """True when PostgreSQL will take this as jsonb and it prints near the length it has here."""
    if isinstance(value, str):
        return "\x00" not in value and _utf8(value)
    if isinstance(value, bool) or value is None:
        return True
    if isinstance(value, (int, float)):
        # jsonb has no infinity and prints an exponent in full: 1e300 as 301 digits, 1e-07 as
        # 0.0000001. A float Python writes with an exponent would outgrow the size measured here.
        return value == value and abs(value) < 1e15 and "e" not in repr(value)
    if depth >= 4:
        return False
    if isinstance(value, list):
        return all(_storable(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return all(_storable(k) and _storable(v, depth + 1) for k, v in value.items())
    return False


def _utf8(value: str) -> bool:
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def clean(results: list[dict], now: datetime) -> list[dict]:
    """The results worth sending to the database, oldest first, one per check and moment."""
    rows = {}
    for given in results:
        try:
            r = Result.model_validate(given)
        except ValidationError:
            continue
        if r.at.tzinfo is None or not now - EARLY <= r.at <= now + LATE:
            continue
        fits = _storable(r.detail) and len(json.dumps(r.detail).encode()) <= 3500
        detail = r.detail if fits else UNSTORABLE
        rows[r.check_id, r.at] = dict(
            check_id=str(r.check_id),
            at=r.at.isoformat(),
            state=r.state,
            # A real column refuses a number too small for it, and no place measures finer.
            latency_ms=None if r.latency_ms is None else round(r.latency_ms, 3),
            loss_pct=None if r.loss_pct is None else round(r.loss_pct, 3),
            detail=detail,
        )
    return sorted(rows.values(), key=lambda row: row["at"])


async def store(db, tenant_id: UUID, vantage_id: UUID | None, results: list[dict]) -> int:
    """Store one place's results and return how many were new.

    The caller supplies the organization and the place from its own authentication,
    never from the payload. `vantage_id` None is the server.
    """
    if len(results) > BATCH:
        raise ValueError("Too many results in one batch")
    rows = clean(results, datetime.now(UTC))
    if not rows:
        return 0
    p = dict(rows=json.dumps(rows), tenant=tenant_id, vantage=vantage_id)
    stored = await db.scalar(_STORE, p)
    if stored:
        await _judge(db, tenant_id, list({r["check_id"] for r in rows}))
    return stored


_NAMED = text("""
    SELECT id,name,device_id,from_server,agents,interval_s,failing_after,min_vantages
    FROM checks
    WHERE tenant_id=:tenant AND id=ANY(CAST(:ids AS uuid[])) AND enabled AND device_id IS NOT NULL
""")
_ONE_AT_A_TIME = text("""
    SELECT pg_advisory_xact_lock(hashtextextended('check:' || id, 0))
    FROM unnest(CAST(:ids AS text[])) AS id ORDER BY id
""")
_LATEST = text("""
    SELECT r.check_id,r.vantage_id,r.at,r.state
    FROM checks c JOIN check_results r ON r.tenant_id=c.tenant_id AND r.check_id=c.id
    WHERE c.tenant_id=:tenant AND c.id=ANY(CAST(:ids AS uuid[]))
      AND r.at > now() - make_interval(secs => c.interval_s * (c.failing_after + 3))
""")


async def _judge(db, tenant_id: UUID, ids: list[str]) -> None:
    """Open or close the alert of each check here that names a device.

    Failing opens it and passing closes it. Partial and unknown change nothing: fewer places
    failing than the check asks for, or no fresh word, is not news about the target.
    """
    from app.services.alert_evaluator import evaluate_check
    from app.services.checks import verdict

    p = dict(tenant=tenant_id, ids=ids)
    named = (await db.execute(_NAMED, p)).mappings().all()
    if not named:
        return
    # One judge at a time for a check, until this transaction ends. Two places reporting
    # together would each find no open alert, and a check being deleted would be judged late.
    await db.execute(_ONE_AT_A_TIME, dict(ids=sorted(str(c["id"]) for c in named)))
    named = (await db.execute(_NAMED, p)).mappings().all()
    results = {}
    for r in (await db.execute(_LATEST, dict(p, ids=[c["id"] for c in named]))).mappings():
        results.setdefault(r["check_id"], []).append(r)
    now = datetime.now(UTC)
    for check in named:
        state = verdict(check, results.get(check["id"], []), now)["state"]
        if state in ("failing", "passing"):
            await evaluate_check(tenant_id, check, state == "failing")


MAX_BYTES = 16 << 10
DELIVERIES = 5
STREAM = "DEVICE_CHECKS"


def parse(subject: str, data: bytes) -> tuple[UUID, dict]:
    """Read one server result. The subject says whose it is, and the body must agree."""
    part = subject.split(".")
    if len(part) != 4 or part[:2] != ["device", "checks"] or len(data) > MAX_BYTES:
        raise ValueError("Not a check result")
    tenant, check = UUID(part[2]), UUID(part[3])
    body = json.loads(data)
    if not isinstance(body, dict):
        raise ValueError("Not a check result")
    if UUID(str(body.pop("tenant_id", ""))) != tenant or UUID(str(body.get("check_id"))) != check:
        raise ValueError("A check result disagrees with its subject")
    return tenant, body


async def write(session, msg):
    """Store one server result. One that cannot be read is dropped: resending cannot mend it."""
    try:
        tenant, body = parse(msg.subject, msg.data)
    except ValueError:
        logger.warning("Check result refused on %s", msg.subject)
        return None
    await store(session, tenant, None, [body])
    return None


async def _run():
    from nats.js import api

    from app.database import AdminAsyncSessionLocal
    from app.services.telemetry_consumer import stop, subscribe

    consumer = None
    try:
        while consumer is None:
            try:
                nc = await nats.connect(settings.NATS_URL)
                try:
                    # Results have a stream of their own so they cannot crowd out device events.
                    await nc.jetstream().add_stream(
                        api.StreamConfig(
                            name=STREAM,
                            subjects=["device.checks.*.*"],
                            max_bytes=32 << 20,
                            max_age=86400,
                            discard=api.DiscardPolicy.OLD,
                        )
                    )
                finally:
                    await nc.close()
                consumer = await subscribe(
                    "device.checks.*.*",
                    "api-check-results",
                    AdminAsyncSessionLocal,
                    write,
                    stream=STREAM,
                    max_deliver=DELIVERIES,
                    standby=True,
                )
            except Exception:
                logger.warning("Check result stream unavailable, retrying")
                await asyncio.sleep(10)
        await asyncio.Event().wait()
    finally:
        await stop(consumer)


def start():
    return asyncio.create_task(_run())
