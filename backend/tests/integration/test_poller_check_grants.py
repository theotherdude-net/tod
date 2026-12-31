"""The poller reads the checks it runs and an organization's tunnel network, and nothing more."""

import re
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

READ = dict(
    checks="id tenant_id kind target port options interval_s timeout_s from_server enabled".split(),
    vpn_config="tenant_id subnet is_enabled".split(),
)


async def test_the_poller_reads_only_the_columns_it_runs_checks_from(admin_engine):
    async with AsyncSession(admin_engine) as db:
        for table, wanted in READ.items():
            rows = await db.execute(
                text("""SELECT column_name,
                    has_column_privilege('poller_user', :table, column_name, 'SELECT'),
                    has_column_privilege('poller_user', :table, column_name, 'INSERT')
                      OR has_column_privilege('poller_user', :table, column_name, 'UPDATE')
                    FROM information_schema.columns
                    WHERE table_schema='public' AND table_name=:table"""),
                dict(table=table),
            )
            rows = rows.all()
            assert sorted(name for name, reads, _ in rows if reads) == sorted(wanted), table
            assert not [name for name, _, writes in rows if writes], table
            may = "has_table_privilege('poller_user', :table, 'DELETE,TRUNCATE,REFERENCES,TRIGGER')"
            assert not await db.scalar(text(f"SELECT {may}"), dict(table=table))


async def test_the_poller_can_run_its_query_and_cannot_read_a_key_or_a_name(admin_engine):
    async with AsyncSession(admin_engine) as db:
        await db.execute(text("SET LOCAL ROLE poller_user"))
        await db.execute(
            text("""SELECT id,tenant_id,kind,target,port,options,interval_s,timeout_s
                FROM checks WHERE from_server AND enabled""")
        )
        await db.execute(text("SELECT tenant_id,subnet FROM vpn_config WHERE is_enabled"))
        await db.rollback()
    for refused in ("SELECT name FROM checks", "SELECT * FROM vpn_config"):
        async with AsyncSession(admin_engine) as db:
            await db.execute(text("SET LOCAL ROLE poller_user"))
            with pytest.raises(DBAPIError, match="permission denied"):
                await db.execute(text(refused))
            await db.rollback()


async def test_the_query_in_the_poller_runs_as_the_poller(admin_engine):
    """The text is read from the Go source, so the query and the grant cannot drift apart."""
    source = Path(__file__).parents[3] / "poller/internal/synthetic/load.go"
    found = re.findall(r"const query = `([^`]+)`", source.read_text())
    assert len(found) == 1, "one query is expected in the loader"
    query = found[0].replace("$1", ":limit")
    assert ":limit" in query and "$" not in query
    async with AsyncSession(admin_engine) as db:
        await db.execute(text("SET LOCAL ROLE poller_user"))
        rows = await db.execute(text(query), dict(limit=5))
        assert len(rows.keys()) == 9
        await db.rollback()
