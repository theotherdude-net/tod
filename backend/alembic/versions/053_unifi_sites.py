"""Store operator-configured UniFi Cloud Connector sites."""

from alembic import op

revision = "053"
down_revision = "052"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE unifi_sites (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        console_id text NOT NULL,
        site_id uuid NOT NULL,
        label text NOT NULL,
        encrypted_key text NOT NULL,
        UNIQUE(console_id,site_id)
    )""")
    op.execute("REVOKE ALL ON unifi_sites FROM PUBLIC, app_user, poller_user, tod_service")
    op.execute("GRANT SELECT, INSERT, DELETE ON unifi_sites TO tod_service")


def downgrade():
    op.drop_table("unifi_sites")
