"""The one way a migration grants on a hypertable to a role that row security applies to.

Row security is written on a hypertable, and its rows live in chunk tables that have no
policy. A new chunk copies the hypertable's table grants and not its column grants, and
TimescaleDB applies a GRANT on a hypertable to the chunks that exist, columns included.
So the grant is made by column, and the role is then removed from the existing chunks.
"""

import re

from alembic import op

BY_COLUMN = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
_NAME = re.compile(r"[a-z_][a-z0-9_]*\Z")


def statement(privileges, table, role="app_user", columns=None):
    """The SQL that grants `privileges` on every column, or the named ones, and closes the chunks."""
    wanted = [p.strip().upper() for p in privileges.split(",")]
    if not all(p in BY_COLUMN for p in wanted):
        raise ValueError(f"Only {', '.join(BY_COLUMN)} can be granted by column")
    for name in (table, *(columns or ())) + (() if role == "PUBLIC" else (role,)):
        if not _NAME.match(name):
            raise ValueError(f"Not a plain lower-case name: {name!r}")
    named = "" if columns is None else f" AND attname IN ({', '.join(repr(c) for c in columns)})"
    return f"""
DO $$
DECLARE
    cols text; part text; granted text := ''; chunk regclass;
BEGIN
    SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO cols FROM pg_attribute
    WHERE attrelid = 'public.{table}'::regclass AND attnum > 0 AND NOT attisdropped{named};
    IF cols IS NULL THEN
        RAISE EXCEPTION 'No column of {table} to grant';
    END IF;
    FOREACH part IN ARRAY ARRAY[{", ".join(repr(p) for p in wanted)}] LOOP
        granted := granted || CASE WHEN granted = '' THEN '' ELSE ', ' END
                   || part || ' (' || cols || ')';
    END LOOP;
    EXECUTE format('GRANT %s ON public.{table} TO {role}', granted);
    FOR chunk IN SELECT inhrelid::regclass FROM pg_inherits
                 WHERE inhparent = 'public.{table}'::regclass LOOP
        EXECUTE format('REVOKE ALL ON %s FROM {role}', chunk);
    END LOOP;
END $$"""


def grant(privileges, table, role="app_user", columns=None):
    op.execute(statement(privileges, table, role, columns))
