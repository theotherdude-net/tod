"""The link health columns in the real profile table: built-in profiles only, and safely repeated."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
REPO = Path(__file__).parents[3]
BUILT_IN = text("""SELECT name, profile_data->'poll_groups'->'interfaces', updated_at
    FROM snmp_profiles WHERE tenant_id IS NULL AND is_system ORDER BY name""")


def migration(name):
    path = next((REPO / "backend/alembic/versions").glob(name))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_built_in_profiles_gain_the_columns_and_an_organizations_profile_does_not(
    admin_session, create_test_tenant
):
    db = admin_session
    seed, change = migration("038_*.py"), migration("*_snmp_link_columns.py")
    after = json.loads((REPO / "poller/internal/snmp/testdata/builtin-interfaces.json").read_text())
    shipped = copy.deepcopy(seed.SEED_PROFILES[0]["profile_data"])
    tenant = await create_test_tenant(db)
    # An organization's own profile with the interface tables as they were shipped.
    mine = await db.scalar(
        text("""INSERT INTO snmp_profiles (tenant_id, name, profile_data)
            VALUES (:t, 'Copy of generic', CAST(:d AS jsonb)) RETURNING id"""),
        dict(t=tenant.id, d=json.dumps(shipped)),
    )

    async def built_in():
        return (await db.execute(BUILT_IN)).all()

    async def own():
        return await db.scalar(
            text("SELECT profile_data FROM snmp_profiles WHERE id = :id"), dict(id=mine)
        )

    async def run(step):
        return await db.run_sync(lambda session: change.rewrite(session.connection(), step))

    try:
        # Other tests empty this table, so the six profiles are put back as migration 038 ships them.
        await db.execute(text("DELETE FROM snmp_profiles WHERE tenant_id IS NULL"))
        for profile in seed.SEED_PROFILES:
            await db.execute(
                text("""INSERT INTO snmp_profiles (tenant_id, name, category, profile_data, is_system)
                    VALUES (NULL, :name, :category, CAST(:d AS jsonb), TRUE)"""),
                dict(
                    name=profile["name"],
                    category=profile["category"],
                    d=json.dumps(profile["profile_data"]),
                ),
            )
        rows = await built_in()
        assert len(rows) == 6
        assert all(group == seed._INTERFACES_GROUP for _, group, _ in rows)
        # The upgrade.
        assert await run(change.with_link_columns) == 6
        rows = await built_in()
        assert all(group == after for _, group, _ in rows), [name for name, *_ in rows]
        # Running it again stores nothing.
        assert await run(change.with_link_columns) == 0
        # The organization's profile was not touched.
        assert await own() == shipped
        # The downgrade gives the interface tables as they were shipped, and again leaves it alone.
        assert await run(change.without_link_columns) == 6
        assert all(group == seed._INTERFACES_GROUP for _, group, _ in await built_in())
        assert await own() == shipped
    finally:
        await db.rollback()
