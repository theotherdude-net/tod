"""Keep check results for the period and size each organization chose.

Revision ID: 075
Revises: 074
"""

from alembic import op

revision = "075"
down_revision = "074"
branch_labels = None
depends_on = None

EVICT = "record_telemetry_eviction(uuid,text,date,integer)"
EXPIRE = "drop_expired_telemetry(timestamptz)"


def evict(sources):
    return f"""CREATE OR REPLACE FUNCTION {EVICT}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF $2 IS NULL OR $2 NOT IN ({sources}) OR $4 NOT BETWEEN 1 AND 10000 OR
               NOT EXISTS (SELECT FROM public.tenants WHERE id=$1) THEN
                RAISE EXCEPTION 'Invalid eviction';
            END IF;
            INSERT INTO public.ingest_gaps AS gap
                (tenant_id,stream,kind,started_at,ended_at,dropped_samples,reason)
            VALUES ($1,$2,'storage_limit',$3::timestamp AT TIME ZONE 'UTC',
                    ($3+1)::timestamp AT TIME ZONE 'UTC',$4,'Storage limit reached')
            ON CONFLICT (tenant_id,stream,started_at) WHERE kind='storage_limit'
            DO UPDATE SET dropped_samples=gap.dropped_samples+excluded.dropped_samples;
        END $$"""


def expire(checks):
    return f"""CREATE OR REPLACE FUNCTION {EXPIRE}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE cutoff timestamptz := least($1, statement_timestamp() - interval '90 days');
        BEGIN
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE source IN ('syslog','trap') AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.telemetry_events'::regclass, older_than => cutoff);
            END IF;
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE source='flow' AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.flow_minutes'::regclass, older_than => cutoff);
                DELETE FROM public.flow_exporters WHERE minute < cutoff;
            END IF;{checks}
        END $$"""


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The sweep that serves logs and flows now decides; a fixed period would override the choice.
    op.execute("SELECT remove_retention_policy('check_results')")
    # A redelivered result is the same check, place and moment. It also serves newest-first reads.
    op.execute("""CREATE UNIQUE INDEX check_results_once ON check_results
        (tenant_id,check_id,at DESC,vantage_id) NULLS NOT DISTINCT""")
    op.execute("DROP INDEX check_results_latest")
    op.execute(evict("'syslog','trap','flow','check'"))
    op.execute(
        expire("""
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE source='check' AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.check_results'::regclass, older_than => cutoff);
            END IF;""")
    )
    # The sweep deletes as the service role.
    op.execute("GRANT DELETE ON check_results TO tod_service")


def downgrade():
    op.execute("REVOKE DELETE ON check_results FROM tod_service")
    op.execute(expire(""))
    op.execute(evict("'syslog','trap','flow'"))
    op.execute("CREATE INDEX check_results_latest ON check_results(tenant_id,check_id,at DESC)")
    op.execute("DROP INDEX check_results_once")
    op.execute("SELECT add_retention_policy('check_results', INTERVAL '30 days')")
