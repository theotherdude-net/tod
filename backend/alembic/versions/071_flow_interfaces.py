"""Flow interface numbers linked to polled interface names.

Revision ID: 071
Revises: 070
"""

from alembic import op

revision = "071"
down_revision = "070"
branch_labels = None
depends_on = None


def upgrade():
    # since is when this number last took this name. Older flows are never given the name.
    op.execute("""CREATE TABLE flow_interfaces (
        tenant_id uuid NOT NULL,
        device_id uuid NOT NULL,
        if_index bigint NOT NULL CHECK (if_index > 0),
        name text NOT NULL,
        since timestamptz NOT NULL,
        PRIMARY KEY (tenant_id,device_id,if_index),
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
    )""")
    op.execute("REVOKE ALL ON flow_interfaces FROM PUBLIC,app_user,poller_user,tod_service")
    op.execute("ALTER TABLE flow_interfaces ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE flow_interfaces FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY tenant_isolation ON flow_interfaces TO app_user
        USING (tenant_id::text=current_setting('app.current_tenant',true))
        WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true))""")
    op.execute("GRANT SELECT ON flow_interfaces TO app_user")


def downgrade():
    op.execute("DROP TABLE flow_interfaces")
