"""System Health compares the database's schema with the one this release ships."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.services import system_checks

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
# Found without the migration tool: migration files are numbered and the newest is the highest.
NEWEST = max(p.name[:3] for p in VERSIONS.glob("[0-9][0-9][0-9]_*.py"))


@pytest.fixture
def check(monkeypatch, isolated_health_checks):
    monkeypatch.setattr(system_checks, "dependencies", AsyncMock(side_effect=lambda: []))
    monkeypatch.setattr(
        system_checks,
        "stored_readings",
        AsyncMock(return_value={"name": "Stored readings", "ok": True, "detail": ""}),
    )
    monkeypatch.setattr(system_checks, "reserved_networks", AsyncMock(return_value=None))

    async def run(revision, major=17, timescale="2.32.3"):
        row = dict(major=major, timescale=timescale, revision=revision, db_bytes=0, age=1,
                   routers=0, protected=0, verified=0)  # fmt: skip
        monkeypatch.setattr(system_checks, "database_summary", AsyncMock(return_value=row))
        checks = (await system_checks.report())["checks"]
        return next(c for c in checks if c["name"] == "Database compatibility")

    return run


def test_shipped_revision_is_the_newest_migration_in_the_tree():
    assert system_checks.shipped_revision() == NEWEST
    assert int(NEWEST) >= 81


async def test_database_at_the_shipped_revision_passes(check):
    found = await check(NEWEST)
    assert found["ok"] is True
    assert found["detail"].startswith(f"PostgreSQL 17 · TimescaleDB 2.32.3 · schema {NEWEST} · ")


async def test_database_behind_the_release_says_which_is_which(check):
    found = await check("069")
    assert found["ok"] is False
    assert (
        f"Database at 069, this release expects {NEWEST}: run the migration job"
        in (found["detail"])
    )


async def test_database_ahead_of_the_release_is_not_told_to_migrate(check):
    found = await check("999")
    assert found["ok"] is False
    assert f"Database at 999, this release expects {NEWEST}" in found["detail"]
    assert "run the migration job" not in found["detail"]
    assert "release that matches the database" in found["detail"]


async def test_no_recorded_revision_and_unreadable_migrations_fail_in_words(check, monkeypatch):
    found = await check(None)
    assert found["ok"] is False and "Database has no recorded schema" in found["detail"]
    monkeypatch.setattr(system_checks, "shipped_revision", lambda: None)
    found = await check(NEWEST)
    assert found["ok"] is False
    assert "this release's migrations could not be read" in found["detail"]


async def test_wrong_database_version_still_fails_at_the_right_schema(check):
    assert (await check(NEWEST, major=16))["ok"] is False
    assert (await check(NEWEST, timescale="2.31.0"))["ok"] is False
