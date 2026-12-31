"""Keep an organization's session out of the chunk tables that store hypertable rows.

Row security is written on a hypertable, but its rows live in chunk tables. Each new chunk
is given the hypertable's table grants and no policy, so a session held to one organization
could read every organization's rows, and add rows where it may write, by naming a chunk.
A grant made column by column is not handed to chunks.

For every role that row security applies to (not the owner, not a superuser, not a role
that bypasses row security, and including PUBLIC), this turns each table grant on a
hypertable into the same grant on each of its columns and removes the role from the chunks
that exist. Reads and writes through the hypertable are unchanged. DELETE, TRUNCATE and
TRIGGER cannot be granted by column and are removed from those roles on hypertables. No
migration grants them there. An installation whose application login was once given every
privilege holds them, and the log names each one removed.

From here on a migration grants on a hypertable to such a role only through
app.hypertable_grants.grant, which grants by column and then removes the role from the
chunks that exist: TimescaleDB applies a GRANT on a hypertable to its existing chunks,
columns included. A column added to a hypertable that the application reads needs its
own grant, made the same way.

Downgrading is for recovery only. It gives the table grants back, except those three, and
chunks made after that carry them again.

Revision ID: 083
Revises: 082
"""

import logging

from alembic import op
from sqlalchemy import text

revision = "083"
down_revision = "082"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

# A grantee that row security applies to: PUBLIC, or a role that neither owns the table
# nor is exempt.
HELD = """
    SELECT c.oid AS rel, a.grantee, a.privilege_type,
           CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(r.rolname) END AS who
    FROM pg_class c
    CROSS JOIN LATERAL aclexplode(c.relacl) a
    LEFT JOIN pg_roles r ON r.oid = a.grantee
    WHERE a.grantee <> c.relowner AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls))"""
HYPERTABLES = """
    SELECT format('%I.%I', hypertable_schema, hypertable_name)::regclass::oid
    FROM timescaledb_information.hypertables"""
# Chunks that such a grantee can still name, by table or by column. Empty when the fix holds.
REACHABLE = f"""
    SELECT i.inhrelid::regclass::text
    FROM pg_inherits i
    WHERE i.inhparent IN ({HYPERTABLES})
      AND (EXISTS (SELECT FROM ({HELD}) g WHERE g.rel = i.inhrelid)
           OR EXISTS (
               SELECT FROM pg_attribute t
               JOIN pg_class c ON c.oid = t.attrelid
               CROSS JOIN LATERAL aclexplode(t.attacl) a
               LEFT JOIN pg_roles r ON r.oid = a.grantee
               WHERE t.attrelid = i.inhrelid AND a.grantee <> c.relowner
                 AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls))))"""
DROPPED = f"""
    SELECT g.rel::regclass::text, g.who, g.privilege_type FROM ({HELD}) g
    WHERE g.rel IN ({HYPERTABLES}) AND g.privilege_type IN ('DELETE','TRUNCATE','TRIGGER')
    ORDER BY 1, 2, 3"""

UPGRADE = f"""
DO $$
DECLARE
    h record; g record; chunk record; p text; cols text; held text[];
BEGIN
    FOR h IN SELECT oid::regclass AS rel FROM pg_class WHERE oid IN ({HYPERTABLES}) LOOP
        SELECT string_agg(quote_ident(attname), ',') INTO cols FROM pg_attribute
        WHERE attrelid = h.rel AND attnum > 0 AND NOT attisdropped;
        FOR g IN SELECT DISTINCT x.grantee, x.who FROM ({HELD}) x
                 WHERE x.rel = h.rel
                    OR x.rel IN (SELECT inhrelid FROM pg_inherits WHERE inhparent = h.rel) LOOP
            SELECT array_agg(x.privilege_type) INTO held FROM ({HELD}) x
            WHERE x.rel = h.rel AND x.grantee = g.grantee;
            IF held IS NOT NULL THEN
                FOREACH p IN ARRAY held LOOP
                    EXECUTE format('REVOKE %s ON %s FROM %s', p, h.rel, g.who);
                    IF p IN ('SELECT','INSERT','UPDATE','REFERENCES') THEN
                        EXECUTE format('GRANT %s (%s) ON %s TO %s', p, cols, h.rel, g.who);
                    END IF;
                END LOOP;
            END IF;
            FOR chunk IN SELECT inhrelid::regclass AS rel FROM pg_inherits WHERE inhparent = h.rel LOOP
                EXECUTE format('REVOKE ALL ON %s FROM %s', chunk.rel, g.who);
            END LOOP;
        END LOOP;
    END LOOP;
END $$"""

DOWNGRADE = f"""
DO $$
DECLARE
    h record; g record; cols text;
BEGIN
    FOR h IN SELECT oid::regclass AS rel FROM pg_class WHERE oid IN ({HYPERTABLES}) LOOP
        SELECT string_agg(quote_ident(attname), ',') INTO cols FROM pg_attribute
        WHERE attrelid = h.rel AND attnum > 0 AND NOT attisdropped;
        FOR g IN SELECT DISTINCT a.privilege_type,
                        CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(r.rolname) END AS who
                 FROM pg_attribute t
                 JOIN pg_class c ON c.oid = t.attrelid
                 CROSS JOIN LATERAL aclexplode(t.attacl) a
                 LEFT JOIN pg_roles r ON r.oid = a.grantee
                 WHERE t.attrelid = h.rel AND t.attnum > 0 AND NOT t.attisdropped
                   AND a.grantee <> c.relowner
                   AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls)) LOOP
            EXECUTE format('REVOKE %s (%s) ON %s FROM %s', g.privilege_type, cols, h.rel, g.who);
            EXECUTE format('GRANT %s ON %s TO %s', g.privilege_type, h.rel, g.who);
        END LOOP;
    END LOOP;
END $$"""


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    for table, who, privilege in bind.execute(text(DROPPED)).all():
        logger.warning("Removing %s on hypertable %s from %s", privilege, table, who)
    op.execute(UPGRADE)
    left = [row[0] for row in bind.execute(text(REACHABLE + " ORDER BY 1 LIMIT 5")).all()]
    if left:
        # A grant made by another role is not removed by this one, and only warns.
        raise RuntimeError(
            "Some chunk tables are still granted to a role that row security applies to, "
            f"for example {', '.join(left)}. Run the migrations as the role that owns the "
            "hypertables, or as a superuser, and try again. Nothing was changed."
        )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(DOWNGRADE)
