"""Revision 084: lost-data rows left by earlier deletions are removed, and its functions
cannot be called."""

import importlib.util
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
PATH = Path(__file__).resolve().parents[2] / "alembic/versions"


def revision():
    (path,) = PATH.glob("*_measurements_go_with_their_owner.py")
    spec = importlib.util.spec_from_file_location("measurements_revision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_upgrade_removes_lost_data_rows_of_deleted_organizations_and_devices(
    admin_session, create_test_tenant, create_test_device
):
    db = admin_session
    tenant = await create_test_tenant(db)
    device = await create_test_device(db, tenant.id, ip_address="192.0.2.25")
    at = datetime.now(UTC)
    gap = text("""INSERT INTO ingest_gaps(kind,poller_instance,tenant_id,device_id,stream,
        started_at,ended_at,dropped_samples,reason)
        VALUES('publish_failure','main',:t,:d,'metrics',:at,:at,1,:why) RETURNING id""")
    rows = {
        "living organization and device": dict(t=tenant.id, d=device.id),
        "living organization, no device": dict(t=tenant.id, d=None),
        "whole installation": dict(t=None, d=None),
        "deleted organization": dict(t=uuid.uuid4(), d=None),
        "deleted organization and device": dict(t=uuid.uuid4(), d=uuid.uuid4()),
        "living organization, deleted device": dict(t=tenant.id, d=uuid.uuid4()),
    }
    ids = {
        why: await db.scalar(gap, dict(p, at=at, why="fixture: " + why)) for why, p in rows.items()
    }
    await db.flush()
    connection = await db.connection()
    counts = await connection.run_sync(lambda sync: revision().remove_orphans(sync.exec_driver_sql))
    left = set(
        (
            await db.execute(
                text("SELECT reason FROM ingest_gaps WHERE id=ANY(:ids)"),
                dict(ids=list(ids.values())),
            )
        ).scalars()
    )
    await db.rollback()
    assert left == {
        "fixture: living organization and device",
        "fixture: living organization, no device",
        "fixture: whole installation",
    }
    # Counted as removed: at least this test's own, whatever else the database held.
    assert counts["organization"] >= 2 and counts["device"] >= 1


async def test_the_two_functions_cannot_be_called_by_any_role(admin_session):
    rows = await admin_session.execute(
        text("""SELECT r.rolname, p.proname FROM pg_roles r, pg_proc p
            WHERE p.proname IN ('tod_forget_device','tod_forget_organization')
              AND NOT r.rolsuper AND r.oid<>p.proowner AND left(r.rolname,3)<>'pg_'
              AND has_function_privilege(r.oid, p.oid, 'EXECUTE')""")
    )
    assert [tuple(row) for row in rows] == []
    shape = await admin_session.execute(
        text("""SELECT proname, prosecdef, CAST(proconfig AS text), CAST(prorettype AS regtype)
            FROM pg_proc WHERE proname IN ('tod_forget_device','tod_forget_organization')
            ORDER BY 1""")
    )
    assert [tuple(r) for r in shape] == [
        ("tod_forget_device", True, "{search_path=pg_catalog}", "trigger"),
        ("tod_forget_organization", True, "{search_path=pg_catalog}", "trigger"),
    ]


async def test_a_migration_role_that_cannot_see_the_owners_removes_nothing(
    admin_session, create_test_tenant, create_test_device
):
    """Row security would make every organization and device look deleted to such a role."""
    db = admin_session
    tenant = await create_test_tenant(db)
    device = await create_test_device(db, tenant.id, ip_address="192.0.2.26")
    gap = await db.scalar(
        text("""INSERT INTO ingest_gaps(kind,poller_instance,tenant_id,device_id,stream,
            started_at,ended_at,dropped_samples,reason)
            VALUES('publish_failure','main',:t,:d,'metrics',now(),now(),1,'fixture') RETURNING id"""),
        dict(t=tenant.id, d=device.id),
    )
    for statement in (
        "CREATE ROLE blind_migrator NOLOGIN",
        "GRANT SELECT ON tenants, devices TO blind_migrator",
        "GRANT SELECT, DELETE ON ingest_gaps TO blind_migrator",
        "CREATE POLICY blind_migrator_all ON ingest_gaps TO blind_migrator USING (true)",
        "SET LOCAL ROLE blind_migrator",
    ):
        await db.execute(text(statement))
    assert await db.scalar(text("SELECT count(*) FROM devices")) == 0
    connection = await db.connection()
    counts = await connection.run_sync(lambda sync: revision().remove_orphans(sync.exec_driver_sql))
    left = await db.scalar(text("SELECT count(*) FROM ingest_gaps WHERE id=:g"), dict(g=gap))
    await db.rollback()
    assert left == 1
    assert counts is None
