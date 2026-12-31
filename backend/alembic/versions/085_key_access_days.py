"""Keep each use of a credential for 90 days, then a daily total.

Revision ID: 085
Revises: 084

The poller records every use of a device's credentials and nothing ever removed a row: about
100 a day for each device. Uses older than 90 days are now added to a daily total for the
organization, device, action and reason, and leave the detailed record. A row that names a
person is never folded.

The record stays append-only for every role. The one function that removes rows runs as the
schema owner, takes no age from its caller and counts each row it removes in the same
statement. Like the functions of revision 068 it relies on the schema owner not being subject
to row security.
"""

from alembic import op

revision = "085"
down_revision = "084"
branch_labels = None
depends_on = None

FOLD = "fold_key_access(uuid,integer)"


def upgrade():
    op.execute("""CREATE TABLE key_access_days (
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        day date NOT NULL,
        device_id uuid,
        action text NOT NULL,
        justification text NOT NULL,
        uses bigint NOT NULL CHECK (uses > 0),
        UNIQUE NULLS NOT DISTINCT (tenant_id, day, device_id, action, justification)
    )""")
    op.execute("ALTER TABLE key_access_days ENABLE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY key_access_days_tenant ON key_access_days
        USING (tenant_id::text = current_setting('app.current_tenant', true)
            OR current_setting('app.current_tenant', true) = 'super_admin')""")
    op.execute("GRANT SELECT ON key_access_days TO app_user, tod_service")
    op.execute("""CREATE FUNCTION fold_key_access(org uuid, batch integer) RETURNS integer
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
        WITH old AS (
            SELECT id FROM public.key_access_log
            WHERE tenant_id = org AND user_id IS NULL
              AND created_at < date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
                             - interval '90 days'
            ORDER BY created_at LIMIT batch
        ), gone AS (
            DELETE FROM public.key_access_log k USING old WHERE k.id = old.id
            RETURNING (k.created_at AT TIME ZONE 'UTC')::date AS day, k.device_id, k.action,
                      coalesce(k.justification, 'system') AS justification
        ), kept AS (
            INSERT INTO public.key_access_days AS d
            SELECT org, day, device_id, action, justification, count(*)
            FROM gone GROUP BY 2, 3, 4, 5
            ON CONFLICT (tenant_id, day, device_id, action, justification)
            DO UPDATE SET uses = d.uses + excluded.uses
        )
        SELECT count(*)::integer FROM gone
        $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {FOLD} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FOLD} TO tod_service")


def downgrade():
    # The uses behind the totals are gone, so the totals go with their table.
    op.execute(f"DROP FUNCTION {FOLD}")
    op.execute("DROP TABLE key_access_days")
