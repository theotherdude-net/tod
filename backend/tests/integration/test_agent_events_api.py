"""Authenticated agent event requests against real PostgreSQL and JetStream."""

import gzip
import hashlib
import json
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address
from uuid import uuid4

import nats
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.config import settings
from app.middleware.rate_limit import setup_rate_limiting
from app.routers import agents
from app.services import event_publisher
from app.services.collector_control import provision

from .test_agent_telemetry import enroll

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
TOKEN = "fixture-agent-token-0000000000000000"


@pytest_asyncio.fixture
async def stack(admin_session, create_test_tenant, create_test_device, monkeypatch):
    """One enrolled agent with an owned site, a binding and an empty raw stream."""
    monkeypatch.setattr(settings, "TOD_COLLECTOR", True)
    row = await enroll(admin_session, create_test_tenant, create_test_device)
    await admin_session.execute(
        text("UPDATE remote_agents SET inventory_site_id=:site,digest=:digest WHERE id=:agent"),
        dict(row, digest=hashlib.sha256(TOKEN.encode()).hexdigest()),
    )
    await admin_session.commit()
    nc = await nats.connect(settings.NATS_URL)
    js = nc.jetstream()
    await provision(js)
    await js.purge_stream("TELEMETRY_RAW")
    app = FastAPI()
    app.include_router(agents.router, prefix="/api")
    setup_rate_limiting(app)
    transport = ASGITransport(app=app, client=(str(IPv6Address(uuid4().int)), 1))
    async with AsyncClient(transport=transport, base_url="http://test") as client:

        async def post(body, token=TOKEN, agent=None):
            return await client.post(
                f"/api/agents/{agent or row['agent']}/events",
                content=gzip.compress(json.dumps(body).encode()),
                headers={"Authorization": f"Agent {token}", "Content-Encoding": "gzip"},
            )

        async def stored():
            # A work queue allows one consumer per subject. Read without consuming.
            state = (await js.stream_info("TELEMETRY_RAW")).state
            found = []
            for seq in range(state.first_seq, state.last_seq + 1 if state.messages else 0):
                msg = await js.get_msg("TELEMETRY_RAW", seq)
                found.append((msg.subject, json.loads(msg.data)))
            return found

        yield dict(row, post=post, stored=stored, js=js, db=admin_session)
    # Other suites expect an empty broker. Leave none of these streams behind.
    for name in ("RAW", "EVENTS", "FLOWS"):
        await js.delete_stream("TELEMETRY_" + name)
    await nc.close()
    if event_publisher._nc is not None:
        await event_publisher._nc.close()
        event_publisher._nc = None
    from app.database import app_engine, engine

    await app_engine.dispose()
    await engine.dispose()


def record(address="192.0.2.11", protocol="syslog", **extra):
    return dict(
        id=str(uuid4()),
        protocol=protocol,
        address=address,
        at=datetime.now(UTC).isoformat(),
        data=b64encode(b"<13>fixture").decode(),
        **extra,
    )


async def counters(stack):
    await stack["db"].rollback()
    return tuple(
        (
            await stack["db"].execute(
                text("SELECT event_unknown,event_rejected FROM remote_agents WHERE id=:agent"),
                stack,
            )
        ).one()
    )


async def test_publishes_only_under_the_enrollment(stack):
    stranger = str(uuid4())
    good = record(tenant_id=stranger, site_id=stranger)
    reply = await stack["post"](
        {
            "events": [good, record(address="192.0.2.12"), record(protocol="trap")],
            "tenant": stranger,
        }
    )
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"received": 3, "rejected": 2}
    ((subject, sent),) = await stack["stored"]()
    assert subject == f"telemetry.raw.main.{stack['tenant']}.{stack['binding']}"
    assert (sent["tenant_id"], sent["site_id"], sent["device_id"], sent["agent_id"]) == tuple(
        str(stack[k]) for k in ("tenant", "site", "device", "agent")
    )
    assert [r["id"] for r in sent["records"]] == [good["id"]]
    assert stranger not in json.dumps(sent)
    assert await counters(stack) == (0, 2)


async def test_replay_after_a_lost_reply_is_stored_once(stack):
    body = {
        "events": [record(), record()],
        "report": {
            "id": str(uuid4()),
            "since": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
            "until": datetime.now(UTC).isoformat(),
            "lost": [
                {"protocol": "syslog", "reason": "overflow", "count": 7},
                {"protocol": "trap", "reason": "overload", "count": 2},
            ],
            "unknown": 4,
        },
    }
    for _ in range(2):
        reply = await stack["post"](body)
        assert reply.json() == {"received": 2, "rejected": 0}
    assert (await stack["js"].stream_info("TELEMETRY_RAW")).state.messages == 1
    await stack["db"].rollback()
    gaps = (
        await stack["db"].execute(
            text("""SELECT kind,stream,reason,dropped_samples,device_id,poller_instance
            FROM ingest_gaps WHERE tenant_id=:tenant ORDER BY stream"""),
            stack,
        )
    ).all()
    instance = f"agent:{stack['agent']}"
    assert gaps == [
        ("agent_drop", "syslog", "overflow", 7, None, instance),
        ("agent_drop", "trap", "overload", 2, None, instance),
    ]
    assert await counters(stack) == (4, 0)
    # A later report is new loss.
    body["report"]["id"] = str(uuid4())
    await stack["post"](dict(body, events=[]))
    assert await counters(stack) == (8, 0)


async def test_revoked_or_foreign_agents_publish_nothing(
    stack, create_test_tenant, create_test_device
):
    other = await enroll(stack["db"], create_test_tenant, create_test_device)
    await stack["db"].commit()
    body = {"events": [record()]}
    assert (await stack["post"](body, token="x" * 40)).status_code == 401
    # A valid token cannot speak for another enrollment at the same address.
    assert (await stack["post"](body, agent=other["agent"])).status_code == 401
    await stack["db"].execute(
        text("UPDATE remote_agents SET revoked_at=now() WHERE id=:agent"), stack
    )
    await stack["db"].commit()
    assert (await stack["post"](body)).status_code == 401
    assert await stack["stored"]() == []


async def test_unassigned_site_rejects_and_counts(stack):
    await stack["db"].execute(
        text("UPDATE remote_agents SET inventory_site_id=NULL WHERE id=:agent"), stack
    )
    await stack["db"].commit()
    reply = await stack["post"]({"events": [record(), record()]})
    assert reply.json() == {"received": 2, "rejected": 2}
    assert await stack["stored"]() == []
    assert await counters(stack) == (0, 2)


async def test_failed_publication_keeps_the_agent_rows(stack, monkeypatch):
    body = {"events": [record(), record(address="192.0.2.12")]}

    async def down(_):
        raise nats.errors.NoRespondersError

    with monkeypatch.context() as patch:
        patch.setattr(agents.agent_events, "publish", down)
        assert (await stack["post"](body)).status_code == 503
    assert await counters(stack) == (0, 0)
    # A full subject refuses new work instead of displacing queued events.
    subject = f"telemetry.raw.main.{stack['tenant']}.{stack['binding']}"
    for i in range(1000):
        await stack["js"].publish(subject, b"x", headers={"Nats-Msg-Id": f"fill-{i}"})
    assert (await stack["post"](body)).status_code == 503
    assert (await stack["js"].stream_info("TELEMETRY_RAW")).state.messages == 1000
    assert await counters(stack) == (0, 0)
    monkeypatch.setattr(settings, "TOD_COLLECTOR", False)
    assert (await stack["post"](body)).status_code == 503


async def test_oversize_body_is_refused_before_database_work(stack):
    reply = await stack["post"]({"events": [record(data2="x" * (600 * 1024))]})
    assert reply.status_code == 413
    assert await stack["stored"]() == []
