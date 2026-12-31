"""What the two database logins the API uses can really do to the version 10 tables.

Every statement here runs as `app_user` or `tod_service` on its own connection.
A superuser passes every grant and policy, so it only prepares and counts rows.
"""

import os
import subprocess
import sys
import uuid

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app import hypertable_grants
from tests.integration.conftest import TEST_APP_USER_DATABASE_URL, TEST_DATABASE_URL
from tests.test_hypertable_grants import HYPERTABLES as NAMED_HYPERTABLES

pytestmark = pytest.mark.integration

# Letters: r SELECT, a INSERT, w UPDATE, d DELETE. First a signed-in person, then the service.
GRANTED = {
    "telemetry_bindings": ("r", "rawd"),
    "telemetry_events": ("r", "rad"),
    "telemetry_retention": ("raw", "r"),
    "telemetry_usage": ("r", "rawd"),
    "telemetry_unmatched": ("", "rawd"),
    "collector_health": ("", "rawd"),
    "telemetry_active_bindings": ("", "r"),
    "mib_names": ("r", "r"),
    "flow_minutes": ("r", "rawd"),
    "flow_exporters": ("r", "rawd"),
    "flow_interfaces": ("r", "raw"),
    "checks": ("rawd", "r"),
    "check_results": ("r", "rad"),
    "interface_health": ("r", "ra"),
    "key_access_days": ("r", "r"),
}
VIEWS = {"telemetry_active_bindings"}
NAMES = {"r": "SELECT", "a": "INSERT", "w": "UPDATE", "d": "DELETE"}
NEVER = ("TRUNCATE", "REFERENCES", "TRIGGER")
# Tables whose rows belong to one organization.
CHUNKS = "_timescaledb_internal"
# The four this version adds, and one that every earlier installation has.
CHUNKED = ["telemetry_events", "flow_minutes", "check_results", "interface_health"]
OLDER = "interface_metrics"
OWNED = [
    table
    for table, (person, _) in GRANTED.items()
    if person and table not in VIEWS and table != "mib_names"
]


async def _try(conn, statement, params=None):
    """Run one statement in a savepoint. Return the refusal, or None when it ran."""
    point = await conn.begin_nested()
    try:
        await conn.execute(text(statement), params or {})
    except DBAPIError as e:
        await point.rollback()
        return str(e.orig)
    await point.rollback()
    return None


async def _can(conn, table, letter, holds_select, column):
    """Whether this login may run one kind of statement, found by running one that touches no row."""
    if letter == "r":
        statement = f"SELECT 1 FROM {table} LIMIT 0"
    elif letter == "a" and holds_select:
        statement = f"INSERT INTO {table} SELECT * FROM {table} WHERE false"
    elif letter == "a":
        statement = f"INSERT INTO {table} DEFAULT VALUES"
    elif letter == "w":
        statement = f"UPDATE {table} SET {column}={column} WHERE false"
    else:
        statement = f"DELETE FROM {table} WHERE false"
    refusal = await _try(conn, statement)
    if refusal is None or (statement.endswith("DEFAULT VALUES") and "null value" in refusal):
        return True
    assert "permission denied for" in refusal, (table, statement, refusal)
    return False


async def _seed(db, create_test_tenant, create_test_device):
    """One row in every organization-owned table, for each of two organizations."""
    ids = []
    for n in (1, 2):
        tenant = await create_test_tenant(db)
        device = await create_test_device(db, tenant.id, ip_address=f"192.0.2.{n}")
        p = dict(t=tenant.id, d=device.id, b=uuid.uuid4(), c=uuid.uuid4())
        for statement in (
            f"""INSERT INTO telemetry_bindings
                (id,tenant_id,device_id,collector,path,listener,protocol,address,enabled)
                VALUES (:b,:t,:d,'main','local','udp514','syslog','192.0.2.{n}',true)""",
            f"""INSERT INTO telemetry_events
                (received_at,id,tenant_id,device_id,source,match,binding_id,binding_revision,
                 message,source_address,collector)
                VALUES (now(),gen_random_uuid(),:t,:d,'syslog','bound',:b,1,'m',
                        '192.0.2.{n}','main')""",
            """INSERT INTO telemetry_retention (tenant_id,source,days) VALUES (:t,'syslog',7)
                ON CONFLICT DO NOTHING""",
            """INSERT INTO telemetry_usage (tenant_id,source,day,rows,bytes)
                VALUES (:t,'syslog',current_date,1,1) ON CONFLICT DO NOTHING""",
            """INSERT INTO flow_minutes
                (minute,batch_id,seq,tenant_id,device_id,binding_id,binding_revision,
                 in_if,out_if,proto,service_port,bytes,packets)
                VALUES (date_trunc('minute',now()),gen_random_uuid(),0,:t,:d,:b,1,1,2,6,443,1,1)""",
            """INSERT INTO flow_exporters (tenant_id,device_id,minute,version,last_seen)
                VALUES (:t,:d,date_trunc('minute',now()),'ipfix',now())""",
            """INSERT INTO flow_interfaces (tenant_id,device_id,if_index,name,since)
                VALUES (:t,:d,1,'ether1',now())""",
            """INSERT INTO checks (id,tenant_id,name,kind,target,port)
                VALUES (:c,:t,'reach','tcp','192.0.2.20',443)""",
            """INSERT INTO check_results (at,tenant_id,check_id,state)
                VALUES (now(),:t,:c,'ok')""",
            """INSERT INTO interface_health (time,tenant_id,device_id,interface)
                VALUES (now(),:t,:d,'ether1')""",
            """INSERT INTO key_access_days (tenant_id,day,device_id,action,justification,uses)
                VALUES (:t,'2026-01-01',:d,'decrypt_credentials','poller_poll',3)""",
        ):
            await db.execute(text(statement), p)
        ids.append(tenant.id)
    await db.commit()
    return ids


async def test_each_role_can_run_exactly_the_statements_it_was_granted(
    admin_engine, app_engine, service_engine
):
    async with admin_engine.connect() as admin:
        first = dict(
            (
                await admin.execute(
                    text("""SELECT table_name, column_name FROM information_schema.columns
                    WHERE table_schema='public' AND ordinal_position=1
                      AND table_name = ANY(:names)"""),
                    dict(names=list(GRANTED)),
                )
            ).all()
        )
    assert sorted(first) == sorted(GRANTED)
    found, extra = {}, []
    for position, (login, engine) in enumerate(
        (("app_user", app_engine), ("tod_service", service_engine))
    ):
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT session_user")) == login
            assert await conn.scalar(text("SELECT current_user")) == login
            for table, wanted in GRANTED.items():
                wanted = wanted[position]
                ran = listed = ""
                for letter in "rawd":
                    if table in VIEWS and letter != "r":
                        continue
                    if await _can(conn, table, letter, "r" in wanted, first[table]):
                        ran += letter
                # The catalogue must agree, and it also answers what no harmless statement can.
                for letter in "rawd":
                    if await conn.scalar(
                        text("SELECT has_table_privilege(current_user, :t, :p)"),
                        dict(t=table, p=NAMES[letter]),
                    ) or (
                        # A hypertable is granted to a person column by column.
                        letter != "d"
                        and await conn.scalar(
                            text("SELECT has_any_column_privilege(current_user, :t, :p)"),
                            dict(t=table, p=NAMES[letter]),
                        )
                    ):
                        listed += letter
                found[login, table] = (ran, listed)
                for p in NEVER:
                    if await conn.scalar(
                        text("SELECT has_table_privilege(current_user, :t, :p)"),
                        dict(t=table, p=p),
                    ):
                        extra.append((login, table, p))
            await conn.rollback()
    wanted = {
        (login, table): (letters[i], letters[i])
        for table, letters in GRANTED.items()
        for i, login in enumerate(("app_user", "tod_service"))
    }
    assert found == wanted
    assert extra == []


async def test_a_person_reaches_only_their_own_organization(
    admin_session, app_session_factory, create_test_tenant, create_test_device
):
    a, b = await _seed(admin_session, create_test_tenant, create_test_device)
    stored = {
        table: await admin_session.scalar(
            text(f"SELECT count(*) FROM {table} WHERE tenant_id=:a"), dict(a=a)
        )
        for table in OWNED
    }
    assert all(stored.values()), stored
    async with app_session_factory(str(a)) as db:
        assert await db.scalar(text("SELECT current_user")) == "app_user"
        for table in OWNED:
            mine, other = (
                await db.execute(
                    text(f"""SELECT count(*) FILTER (WHERE tenant_id=:a),
                        count(*) FILTER (WHERE tenant_id<>:a) FROM {table}"""),
                    dict(a=a),
                )
            ).one()
            assert (mine, other) == (stored[table], 0), table
        conn = await db.connection()
        # Their own organization's check and retention can be written.
        own = dict(t=a, name="own")
        check = "INSERT INTO checks (tenant_id,name,kind,target,port) VALUES (:t,:name,'tcp','192.0.2.21',443)"
        keep = "INSERT INTO telemetry_retention (tenant_id,source,days) VALUES (:t,'trap',7)"
        assert await _try(conn, check, own) is None
        assert await _try(conn, keep, own) is None
        # Nothing can be written into, moved into, changed in or removed from another one.
        for statement in (check, keep, "UPDATE checks SET tenant_id=:t WHERE name='reach'"):
            refusal = await _try(conn, statement, dict(t=b, name="theirs"))
            assert refusal and "row-level security" in refusal, (statement, refusal)
        for statement in (
            "UPDATE checks SET name='taken' WHERE tenant_id=:t",
            "DELETE FROM checks WHERE tenant_id=:t",
            "UPDATE telemetry_retention SET days=1 WHERE tenant_id=:t",
        ):
            assert (await db.execute(text(statement), dict(t=b))).rowcount == 0, statement
    # A session that never chose an organization reads nothing.
    async with app_session_factory() as db:
        for table in OWNED:
            assert await db.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
    assert (
        await admin_session.scalar(
            text("SELECT count(*) FROM checks WHERE tenant_id=:b AND name='reach'"), dict(b=b)
        )
        == 1
    )


async def test_the_service_role_reaches_every_organization_and_is_the_real_login(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    a, b = await _seed(admin_session, create_test_tenant, create_test_device)
    async with service_engine.connect() as conn:
        assert await conn.scalar(text("SELECT session_user")) == "tod_service"
        assert (
            await conn.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")
            )
        ).one() == (False, True)
        # Shared jobs store and read for every organization, with no organization set.
        for table in OWNED + ["telemetry_active_bindings"]:
            seen = await conn.scalar(
                text(f"SELECT count(DISTINCT tenant_id) FROM {table} WHERE tenant_id = ANY(:ids)"),
                dict(ids=[a, b]),
            )
            assert seen == 2, table
        # It may not change what a person configures.
        for statement in (
            "UPDATE checks SET enabled=false",
            "DELETE FROM checks",
            "UPDATE telemetry_retention SET days=1",
            "UPDATE check_results SET state='fail'",
            "DELETE FROM interface_health",
            "DELETE FROM flow_interfaces",
            "DELETE FROM mib_names",
        ):
            refusal = await _try(conn, statement)
            assert refusal and "permission denied for" in refusal, (statement, refusal)
        await conn.rollback()


async def _metrics(db, tenants, age="0"):
    for tenant in tenants:
        await db.execute(
            text(f"""INSERT INTO {OLDER} (time,device_id,tenant_id,interface)
                VALUES (now() - interval '{age} days',gen_random_uuid(),:t,'ether1')"""),
            dict(t=tenant),
        )
    await db.commit()


REACH = "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
BY_COLUMN = "SELECT,INSERT,UPDATE,REFERENCES"


async def test_a_person_cannot_read_another_organization_through_a_chunk(
    admin_session, app_session_factory, service_engine, create_test_tenant, create_test_device
):
    """A hypertable keeps its rows in chunk tables, and the policy is written on the parent."""
    a, b = await _seed(admin_session, create_test_tenant, create_test_device)
    await _metrics(admin_session, (a, b))
    kept = CHUNKED + [OLDER]
    children = (
        "SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent=CAST(:t AS regclass)"
    )
    try:
        # No hypertable compresses, so there is no second kind of chunk.
        assert not await admin_session.scalar(
            text(
                "SELECT count(*) FROM timescaledb_information.hypertables WHERE compression_enabled"
            )
        )
        holding = []
        for table in kept:
            for chunk in (await admin_session.scalars(text(children), dict(t=table))).all():
                if await admin_session.scalar(
                    text(f"SELECT count(*) FROM {chunk} WHERE tenant_id=:b"), dict(b=b)
                ):
                    holding.append((table, chunk))
        assert sorted({table for table, _ in holding}) == sorted(kept)

        async def refused(conn, table, chunk):
            oid = await conn.scalar(text("SELECT CAST(:c AS regclass)::oid"), dict(c=chunk))
            for attempt in (
                f"SELECT count(*) FROM {chunk}",
                f"SELECT tenant_id FROM {chunk} LIMIT 1",
                f"SELECT table_to_xml({oid}::regclass, true, false, '')",
                f"COPY {chunk} TO STDOUT",
                f"INSERT INTO {chunk} SELECT * FROM {chunk}",
                f"UPDATE {chunk} SET tenant_id=tenant_id",
                f"DELETE FROM {chunk}",
            ):
                refusal = await _try(conn, attempt)
                assert refusal and "permission denied for table" in refusal, (
                    table,
                    attempt,
                    refusal,
                )

        async with app_session_factory(str(a)) as db:
            conn = await db.connection()
            for table, chunk in holding:
                await refused(conn, table, chunk)
            # Through the table itself they still read their own rows and nobody else's.
            for table in kept:
                mine, other = (
                    await db.execute(
                        text(f"""SELECT count(*) FILTER (WHERE tenant_id=:a),
                            count(*) FILTER (WHERE tenant_id<>:a) FROM {table}"""),
                        dict(a=a),
                    )
                ).one()
                assert (mine, other) == (1, 0), table
            # A chunk the person's own write has just made is closed to them at once.
            before = set((await db.scalars(text(children), dict(t=OLDER))).all())
            await db.execute(
                text(f"""INSERT INTO {OLDER} (time,device_id,tenant_id,interface)
                    VALUES (now() - interval '45 days',gen_random_uuid(),:a,'ether2')"""),
                dict(a=a),
            )
            made = set((await db.scalars(text(children), dict(t=OLDER))).all()) - before
            assert len(made) == 1
            await refused(conn, OLDER, made.pop())
            assert await db.scalar(text(f"SELECT count(*) FROM {OLDER}")) == 2
        # A chunk the service has just made by storing an event is closed too, with no step between.
        before = set(
            (await admin_session.scalars(text(children), dict(t="telemetry_events"))).all()
        )
        async with service_engine.connect() as conn:
            await conn.execute(
                text("""INSERT INTO telemetry_events
                    (received_at,id,tenant_id,source,match,binding_id,binding_revision,
                     message,source_address,collector)
                    VALUES (now() - interval '3 days',gen_random_uuid(),:t,'syslog','bound',
                            gen_random_uuid(),1,'m','192.0.2.2','main')"""),
                dict(t=b),
            )
            await conn.commit()
        made = (
            set((await admin_session.scalars(text(children), dict(t="telemetry_events"))).all())
            - before
        )
        assert len(made) == 1
        async with app_session_factory(str(a)) as db:
            await refused(await db.connection(), "telemetry_events", made.pop())
            assert await db.scalar(text("SELECT count(*) FROM telemetry_events")) == 1
    finally:
        await admin_session.rollback()
        await admin_session.execute(
            text(f"DELETE FROM {OLDER} WHERE tenant_id = ANY(:ids)"), dict(ids=[a, b])
        )
        await admin_session.commit()


HYPERTABLES = """WITH h AS (SELECT format('%I.%I', hypertable_schema, hypertable_name)::regclass AS rel
    FROM timescaledb_information.hypertables) """


# Chunks granted, as a table or by column, to anyone row security applies to: PUBLIC, or a
# role that neither owns the chunk nor is exempt. The product's own health check asks the same.
OPEN_CHUNKS = (
    HYPERTABLES
    + """SELECT i.inhrelid::regclass::text FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
    WHERE i.inhparent IN (SELECT rel FROM h) AND (
        EXISTS (SELECT FROM aclexplode(c.relacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
                WHERE a.grantee <> c.relowner AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls)))
        OR EXISTS (SELECT FROM pg_attribute t CROSS JOIN LATERAL aclexplode(t.attacl) a
                   LEFT JOIN pg_roles r ON r.oid = a.grantee
                   WHERE t.attrelid = c.oid AND a.grantee <> c.relowner
                     AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls))))"""
)


async def test_no_chunk_and_no_hypertable_is_granted_to_a_person_as_a_table(admin_session):
    """What keeps the rule above true for tables and columns added later."""
    # The list the migration rule in tests/test_hypertable_grants.py goes by.
    assert (
        tuple(
            await admin_session.scalars(
                text(HYPERTABLES + "SELECT rel::regclass::text FROM h ORDER BY 1")
            )
        )
        == NAMED_HYPERTABLES
    )
    loose = (
        await admin_session.execute(
            text(
                HYPERTABLES
                + """SELECT c.oid::regclass::text FROM pg_class c
                WHERE (c.oid IN (SELECT rel FROM h) OR c.oid IN
                       (SELECT inhrelid FROM pg_inherits WHERE inhparent IN (SELECT rel FROM h)))
                  AND has_table_privilege('app_user', c.oid, :reach)"""
            ),
            dict(reach=REACH),
        )
    ).all()
    assert loose == []
    assert (await admin_session.execute(text(OPEN_CHUNKS))).all() == []
    by_column = (
        await admin_session.execute(
            text(
                HYPERTABLES
                + """SELECT i.inhrelid::regclass::text FROM pg_inherits i
                WHERE i.inhparent IN (SELECT rel FROM h)
                  AND has_any_column_privilege('app_user', i.inhrelid, :p)"""
            ),
            dict(p=BY_COLUMN),
        )
    ).all()
    assert by_column == []
    # A hypertable the person reads is readable in every column: one added without its grant
    # would break every query that names it.
    partial = (
        await admin_session.execute(
            text(
                HYPERTABLES
                + """SELECT a.attrelid::regclass::text, a.attname FROM pg_attribute a
                WHERE a.attrelid IN (SELECT rel FROM h) AND a.attnum > 0 AND NOT a.attisdropped
                  AND has_any_column_privilege('app_user', a.attrelid, 'SELECT')
                  AND NOT has_column_privilege('app_user', a.attrelid, a.attname, 'SELECT')"""
            )
        )
    ).all()
    assert partial == []


async def test_the_retention_job_of_an_older_table_still_drops_a_due_chunk(
    admin_engine, admin_session, create_test_tenant
):
    tenant = (await create_test_tenant(admin_session)).id
    await _metrics(admin_session, (tenant,), age="200")
    due = text("""SELECT count(*) FROM timescaledb_information.chunks
        WHERE hypertable_name=:t AND range_end < now() - interval '90 days'""")
    assert await admin_session.scalar(due, dict(t=OLDER)) >= 1
    job = await admin_session.scalar(
        text("""SELECT job_id FROM timescaledb_information.jobs
            WHERE proc_name='policy_retention' AND hypertable_name=:t"""),
        dict(t=OLDER),
    )
    assert job
    await admin_session.commit()
    async with admin_engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text(f"CALL run_job({int(job)})"))
    assert await admin_session.scalar(due, dict(t=OLDER)) == 0


async def test_the_schema_change_arrives_from_the_last_release_and_goes_back(admin_engine):
    """An installation of the release before, with a chunk already stored, upgraded and downgraded."""
    name = "reach_" + uuid.uuid4().hex[:12]
    url = make_url(TEST_DATABASE_URL).set(database=name)
    env = dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False))
    env.setdefault("CREDENTIAL_ENCRYPTION_KEY", "LLLjnfBZTSycvL2U07HDSxUeTtLxb9cZzryQl0R9E4w=")
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    def alembic(*args):
        done = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            capture_output=True,
            text=True,
            cwd=backend,
            env=env,
        )
        assert done.returncode == 0, done.stderr[-3000:]
        return done.stderr

    async def state(db):
        """The version, then whether app_user holds the old table as a table and its chunks at all."""
        version = await db.scalar(text("SELECT version_num FROM alembic_version"))
        table = await db.scalar(
            text(f"SELECT has_table_privilege('app_user', '{OLDER}', 'SELECT,INSERT')")
        )
        columns = await db.scalar(
            text(f"SELECT has_any_column_privilege('app_user', '{OLDER}', 'SELECT')")
        )
        chunks = (
            await db.scalars(
                text(f"""SELECT has_table_privilege('app_user', inhrelid, 'SELECT')
                    FROM pg_inherits WHERE inhparent='{OLDER}'::regclass""")
            )
        ).all()
        print("EXP", version, "table grant", table, "column grant", columns, "chunks", chunks)
        return version, table, columns, chunks

    async with admin_engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text(f"CREATE DATABASE {name}"))
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as db:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
            await db.commit()
        alembic("upgrade", "067")
        async with engine.connect() as db:
            tenant = uuid.uuid4()
            await db.execute(
                text("INSERT INTO tenants(id,name) VALUES (:t,'fixture')"), dict(t=tenant)
            )
            await db.execute(
                text(f"""INSERT INTO {OLDER} (time,device_id,tenant_id,interface)
                    VALUES (now(),gen_random_uuid(),:t,'ether1')"""),
                dict(t=tenant),
            )
            # As on an installation whose application login was once given every privilege,
            # and one table opened to every role.
            await db.execute(text(f"GRANT ALL ON {OLDER} TO app_user"))
            await db.execute(text("GRANT SELECT ON health_metrics TO PUBLIC"))
            await db.execute(
                text("""INSERT INTO health_metrics (time,device_id,tenant_id)
                    VALUES (now(),gen_random_uuid(),:t)"""),
                dict(t=tenant),
            )
            await db.commit()
            assert await state(db) == ("067", True, True, [True])
            assert await db.scalar(
                text(f"SELECT has_table_privilege('app_user', '{OLDER}', 'DELETE')")
            )
            assert len((await db.execute(text(OPEN_CHUNKS))).all()) == 2
        alembic("upgrade", "082")
        async with engine.connect() as db:
            assert await state(db) == ("082", True, True, [True])
            print(
                "EXP app_user table grants on hypertables before:",
                (
                    await db.execute(
                        text(
                            """SELECT hypertable_name, has_table_privilege('app_user', format('%I.%I', hypertable_schema, hypertable_name), 'SELECT'),
                   has_table_privilege('app_user', format('%I.%I', hypertable_schema, hypertable_name), 'INSERT'),
                   has_table_privilege('app_user', format('%I.%I', hypertable_schema, hypertable_name), 'UPDATE'),
                   has_table_privilege('app_user', format('%I.%I', hypertable_schema, hypertable_name), 'DELETE')
                   FROM timescaledb_information.hypertables ORDER BY 1"""
                        )
                    )
                ).all(),
            )
        said = alembic("upgrade", "083")
        # The log names each privilege that cannot be kept by column and was removed.
        for privilege in ("DELETE", "TRUNCATE", "TRIGGER"):
            assert f"Removing {privilege} on hypertable {OLDER} from app_user" in said, said[-2000:]
        assert "Removing SELECT" not in said and "from tod_service" not in said
        async with engine.connect() as db:
            assert await state(db) == ("083", False, True, [False])
            assert (await db.execute(text(OPEN_CHUNKS))).all() == []
            assert not await db.scalar(
                text(
                    f"SELECT has_table_privilege('app_user', '{OLDER}', 'DELETE,TRUNCATE,TRIGGER')"
                )
            )
            # Every role keeps its read of the opened table, now by column.
            assert (
                await db.scalar(
                    text("""SELECT count(*) FROM pg_attribute t CROSS JOIN LATERAL aclexplode(t.attacl) a
                    WHERE t.attrelid='health_metrics'::regclass AND a.grantee=0
                      AND a.privilege_type='SELECT'""")
                )
                >= 3
            )
            assert not await db.scalar(
                text("""SELECT count(*) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
                    WHERE c.oid='health_metrics'::regclass AND a.grantee=0""")
            )
            # A column added later needs its own grant. TimescaleDB applies a GRANT on a
            # hypertable to the chunks that exist, columns included, so the grant is followed
            # by taking the role off those chunks again. A chunk made afterwards has nothing.
            await db.execute(text(f"ALTER TABLE {OLDER} ADD COLUMN reach_extra integer"))
            print("EXP open chunks after ADD COLUMN:", (await db.execute(text(OPEN_CHUNKS))).all())
            await db.execute(
                text(f"GRANT SELECT (reach_extra), INSERT (reach_extra) ON {OLDER} TO app_user")
            )
            opened = (await db.scalars(text(OPEN_CHUNKS))).all()
            print("EXP open chunks after the column GRANT:", opened)
            print(
                "EXP column grants on them:",
                (
                    await db.execute(
                        text("""SELECT t.attrelid::regclass::text, t.attname, t.attacl::text
                        FROM pg_attribute t JOIN pg_inherits i ON i.inhrelid = t.attrelid
                        WHERE i.inhparent = CAST(:o AS regclass) AND t.attacl IS NOT NULL"""),
                        dict(o=OLDER),
                    )
                ).all(),
            )
            assert len(opened) == 1
            # The same grant made the way migrations must make it leaves nothing open.
            await db.execute(
                text(f"REVOKE SELECT (reach_extra), INSERT (reach_extra) ON {OLDER} FROM app_user")
            )
            await db.execute(text(f"REVOKE ALL ON {opened[0]} FROM app_user"))
            await db.execute(
                text(hypertable_grants.statement("SELECT, INSERT", OLDER, columns=("reach_extra",)))
            )
            assert (await db.execute(text(OPEN_CHUNKS))).all() == []
            await db.execute(
                text(f"""INSERT INTO {OLDER} (time,device_id,tenant_id,interface,reach_extra)
                    VALUES (now() - interval '60 days',gen_random_uuid(),:t,'ether9',7)"""),
                dict(t=tenant),
            )
            await db.commit()
            chunks = (
                await db.scalars(
                    text(
                        f"SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent='{OLDER}'::regclass"
                    )
                )
            ).all()
            assert len(chunks) == 2
            assert (await db.execute(text(OPEN_CHUNKS))).all() == []
        person = create_async_engine(
            make_url(TEST_APP_USER_DATABASE_URL).set(database=name), poolclass=NullPool
        )
        try:
            async with person.connect() as p:
                assert await p.scalar(text("SELECT current_user")) == "app_user"
                await p.execute(
                    text("SELECT set_config('app.current_tenant', :t, true)"), dict(t=str(tenant))
                )
                assert (
                    await p.execute(text(f"SELECT reach_extra FROM {OLDER} ORDER BY 1 NULLS FIRST"))
                ).all() == [(None,), (7,)]
                for chunk in chunks:
                    refusal = await _try(p, f"SELECT reach_extra FROM {chunk}")
                    assert refusal and "permission denied for table" in refusal, (chunk, refusal)
                await p.rollback()
        finally:
            await person.dispose()
        async with engine.connect() as db:
            await db.execute(text(f"ALTER TABLE {OLDER} DROP COLUMN reach_extra"))
            await db.commit()
        alembic("downgrade", "082")
        async with engine.connect() as db:
            version, table, columns, _ = await state(db)
            assert (version, table, columns) == ("082", True, True)
        alembic("upgrade", "083")
        async with engine.connect() as db:
            assert await state(db) == ("083", False, True, [False, False])
            assert (await db.execute(text(OPEN_CHUNKS))).all() == []
            assert await db.scalar(text(f"SELECT count(*) FROM {OLDER}")) == 2
    finally:
        await engine.dispose()
        async with admin_engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def test_system_health_says_when_a_chunk_is_open(admin_session, service_engine, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.services import system_checks

    monkeypatch.setattr(system_checks, "AdminAsyncSessionLocal", async_sessionmaker(service_engine))
    await _metrics(admin_session, (uuid.uuid4(),))
    chunk = await admin_session.scalar(
        text(
            f"SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent='{OLDER}'::regclass LIMIT 1"
        )
    )
    try:
        assert (await system_checks.stored_data_isolation())["ok"] is True
        for grant, said in (
            (f"GRANT SELECT ON {chunk} TO app_user", "1 stored-data table is"),
            (f"GRANT SELECT (tenant_id) ON {chunk} TO PUBLIC", "1 stored-data table is"),
        ):
            await admin_session.execute(text(grant))
            await admin_session.commit()
            found = await system_checks.stored_data_isolation()
            assert found["ok"] is False and said in found["detail"], found
            await admin_session.execute(text(f"REVOKE ALL ON {chunk} FROM app_user, PUBLIC"))
            await admin_session.commit()
        # The service's own grant on a chunk is not a fault: it is exempt from row security.
        assert (await system_checks.stored_data_isolation())["ok"] is True
    finally:
        await admin_session.rollback()
        await admin_session.execute(text(f"REVOKE ALL ON {chunk} FROM app_user, PUBLIC"))
        await admin_session.execute(text(f"DELETE FROM {OLDER} WHERE interface='ether1'"))
        await admin_session.commit()
