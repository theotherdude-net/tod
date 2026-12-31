"""Web-managed operator SSH public keys."""

from alembic import op

revision = "059"
down_revision = "058"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE terminal_keys (
        id uuid PRIMARY KEY,
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name varchar(64) NOT NULL,
        fingerprint text UNIQUE NOT NULL,
        token_hash text UNIQUE NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute("ALTER TABLE terminal_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE terminal_keys FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY terminal_tenant ON terminal_keys
        USING (tenant_id::text=current_setting('app.current_tenant',true))
        WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true))""")
    op.execute("REVOKE ALL ON terminal_keys FROM PUBLIC, app_user, poller_user, tod_service")
    op.execute("GRANT SELECT, INSERT, DELETE ON terminal_keys TO app_user")
    op.execute("GRANT SELECT ON terminal_keys TO tod_service")


def downgrade():
    op.drop_table("terminal_keys")
