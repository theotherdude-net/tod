"""Tenant-scoped controller snapshots and remote service checks."""

from alembic import op

revision = "052"
down_revision = "051"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE integration_observations (
        tenant_id uuid REFERENCES tenants(id) ON DELETE CASCADE,
        provider text NOT NULL,
        integration_id uuid NOT NULL,
        site_id uuid NOT NULL,
        subject text NOT NULL,
        observed_at timestamptz NOT NULL,
        payload jsonb NOT NULL,
        PRIMARY KEY (tenant_id,provider,integration_id,site_id,subject,observed_at)
    )""")
    op.execute("CREATE INDEX observation_age ON integration_observations(observed_at)")
    op.execute("ALTER TABLE integration_observations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE integration_observations FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY observation_owner ON integration_observations
        USING (tenant_id::text = current_setting('app.current_tenant', true))""")
    op.execute("REVOKE ALL ON integration_observations FROM app_user, poller_user, tod_service")
    op.execute("GRANT SELECT, INSERT, DELETE ON integration_observations TO app_user")
    op.execute("GRANT DELETE, SELECT ON integration_observations TO tod_service")


def downgrade():
    op.drop_table("integration_observations")
