"""A pooled connection is tested when it may have died, not each time it is used."""

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import database

from .conftest import TEST_DATABASE_URL


@pytest_asyncio.fixture
async def pooled():
    engine = create_async_engine(TEST_DATABASE_URL, pool_size=1, max_overflow=0)
    database.check_idle_connections(engine)
    yield engine
    await engine.dispose()


async def _statements(engine, work):
    """Transaction control and connection tests sent. The driver logs no prepared statement."""
    async with engine.connect() as db:
        driver = (await db.get_raw_connection()).driver_connection
    sent = []

    def record(query):
        sent.append(query.query.strip())

    driver.add_query_logger(record)
    await work()
    await asyncio.sleep(0)  # loggers run on the loop
    driver.remove_query_logger(record)
    return sent


async def _lookup(engine):
    async with AsyncSession(engine) as db:
        assert await db.scalar(text("SELECT 1")) == 1


@pytest.mark.asyncio
async def test_connection_in_use_is_not_tested_again(pooled):
    async def work():
        for _ in range(3):
            await _lookup(pooled)

    sent = await _statements(pooled, work)
    assert sent.count("BEGIN;") == 3
    assert ";" not in sent


@pytest.mark.asyncio
async def test_lookups_made_for_every_reading_open_no_transaction(pooled, monkeypatch):
    from app.services import alert_evaluator, link_health

    device, tenant = str(uuid.uuid4()), str(uuid.uuid4())
    memory = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
    for module in (alert_evaluator, link_health):
        monkeypatch.setattr(module, "AdminAsyncSessionLocal", async_sessionmaker(pooled))

    async def work():
        assert await alert_evaluator._get_device_alert_state(device) == ([], set(), set())
        assert not await alert_evaluator._has_open_alert(device, None, "offline")
        assert not await alert_evaluator._has_open_alert(device, str(uuid.uuid4()))
        await link_health.alert_metrics(tenant, device, datetime.now(UTC), [{"name": "a"}], memory)

    await work()  # the driver looks up an array type once for each new connection
    assert await _statements(pooled, work) == []


@pytest.mark.asyncio
async def test_a_write_after_a_lookup_can_still_be_undone(pooled):
    """The setting must not stay on the connection: its next user may be storing readings."""

    async def lookup():
        async with AsyncSession(pooled) as db:
            await database.without_transaction(db)
            return await db.scalar(text("SELECT pg_backend_pid()"))

    async with AsyncSession(pooled) as db:
        await db.execute(text("CREATE TEMP TABLE kept (n int)"))
        await db.commit()
    first = await lookup()

    async def undone():
        async with AsyncSession(pooled) as db:
            assert await db.scalar(text("SELECT pg_backend_pid()")) == first
            await db.execute(text("INSERT INTO kept VALUES (1)"))
            await db.rollback()

    sent = await _statements(pooled, undone)
    assert [s.split()[0].strip(";") for s in sent] == ["BEGIN", "ROLLBACK"]
    async with AsyncSession(pooled) as db:
        assert await db.scalar(text("SELECT count(*) FROM kept")) == 0


@pytest.mark.asyncio
async def test_connection_left_idle_is_tested(pooled, monkeypatch):
    monkeypatch.setattr(database, "TEST_AFTER_IDLE", 0)
    sent = await _statements(pooled, lambda: _lookup(pooled))
    assert ";" in sent


@pytest.mark.asyncio
async def test_connection_closed_by_the_server_is_replaced(pooled, admin_engine):
    async with pooled.connect() as db:
        old = await db.scalar(text("SELECT pg_backend_pid()"))
    async with admin_engine.connect() as db:
        assert await db.scalar(text("SELECT pg_terminate_backend(:p)"), {"p": old})
    await asyncio.sleep(0.2)
    async with pooled.connect() as db:
        assert await db.scalar(text("SELECT pg_backend_pid()")) != old


@pytest.mark.asyncio
async def test_failed_test_replaces_the_connection(pooled, monkeypatch):
    """The network can drop a connection without the driver being told."""
    monkeypatch.setattr(database, "TEST_AFTER_IDLE", 0)
    async with pooled.connect() as db:
        old = await db.scalar(text("SELECT pg_backend_pid()"))
    dialect = pooled.sync_engine.dialect
    real, failed = dialect.do_ping, []

    def ping(connection):
        if not failed:
            failed.append(1)
            connection.driver_connection.terminate()
            raise dialect.loaded_dbapi.InterfaceError("connection is closed")
        return real(connection)

    monkeypatch.setattr(dialect, "do_ping", ping)
    async with pooled.connect() as db:
        assert await db.scalar(text("SELECT pg_backend_pid()")) != old
    assert failed


def test_both_application_pools_use_the_idle_check():
    for engine in (database.engine, database.app_engine):
        pool = engine.sync_engine.pool
        assert not pool._pre_ping
        assert database.returned in pool.dispatch.checkin
        assert any(f.__name__ == "taken" for f in pool.dispatch.checkout)
