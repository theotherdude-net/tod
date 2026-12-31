"""Record flows removed at an organization's storage limit.

Revision ID: 074
Revises: 073
"""

from alembic import op

revision = "074"
down_revision = "073"
branch_labels = None
depends_on = None

EVICT = "record_telemetry_eviction(uuid,text,date,integer)"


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


def upgrade():
    # 070 let the sweep delete flows at the limit but this function still refused to record it,
    # so the deletion was rolled back and the organization stayed over its limit.
    op.execute(evict("'syslog','trap','flow'"))


def downgrade():
    op.execute(evict("'syslog','trap'"))
