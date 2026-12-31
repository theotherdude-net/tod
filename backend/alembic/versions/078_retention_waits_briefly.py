"""Stop the hourly retention sweep from queueing readers behind it.

Dropping a chunk of a table with foreign keys takes the strongest lock on every table it
references (devices, sites, tenants, checks), even when there is nothing to drop. Behind one
long reader, every later reader of those tables then waited for the sweep.

Revision ID: 078
Revises: 077
"""

from alembic import op

revision = "078"
down_revision = "077"
branch_labels = None
depends_on = None

EXPIRE = "drop_expired_telemetry(timestamptz)"
USAGE = {"telemetry_events": "source IN ('syslog','trap')", "flow_minutes": "source='flow'"}
USAGE["check_results"] = "source='check'"
AFTER = {"flow_minutes": "DELETE FROM public.flow_exporters WHERE minute < cutoff;"}


def _old(table):
    return f"""
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE {USAGE[table]} AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.{table}'::regclass, older_than => cutoff);
                {AFTER.get(table, "")}
            END IF;"""


def _brief(table, cutoff="cutoff", unused="true"):
    # Asks for the locks only when a chunk is due, waits at most two seconds for each, and
    # tries again at the next sweep. A drop asks for several tables in turn, so readers of one
    # can wait once for each.
    return f"""
            BEGIN
                IF {unused} THEN
                    IF EXISTS (SELECT FROM public.show_chunks(
                            'public.{table}'::regclass, older_than => {cutoff})) THEN
                        PERFORM public.drop_chunks(
                            'public.{table}'::regclass, older_than => {cutoff});
                    END IF;
                    {AFTER.get(table, "")}
                END IF;
            EXCEPTION WHEN lock_not_available THEN
                RAISE WARNING 'Expired % rows are kept until the next sweep: a table was in use',
                    '{table}';
            END;"""


def _unused(table):
    return f"""NOT EXISTS (SELECT FROM public.telemetry_usage
                WHERE {USAGE[table]} AND day < (cutoff AT TIME ZONE 'UTC')::date)"""


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    body = "".join(_brief(t, unused=_unused(t)) for t in USAGE)
    # Link health keeps a fixed 14 days: a row per interface per poll is larger than its
    # counters row, and its rules look back one day. The scheduled policy it had (90 days)
    # waits for the same lock with no limit, so the sweep takes it over.
    body += _brief("interface_health", "statement_timestamp() - interval '14 days'")
    op.execute("SELECT remove_retention_policy('interface_health', if_exists => true)")
    op.execute(f"""CREATE OR REPLACE FUNCTION {EXPIRE}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog SET lock_timeout='2s' AS $$
        DECLARE cutoff timestamptz := least($1, statement_timestamp() - interval '90 days');
        BEGIN{body}
        END $$""")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    body = "".join(_old(t) for t in USAGE)
    op.execute(f"""CREATE OR REPLACE FUNCTION {EXPIRE}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE cutoff timestamptz := least($1, statement_timestamp() - interval '90 days');
        BEGIN{body}
        END $$""")
    op.execute("SELECT add_retention_policy('interface_health', INTERVAL '90 days')")
