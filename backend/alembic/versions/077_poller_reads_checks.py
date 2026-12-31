"""Let the poller read the checks it runs and each organization's tunnel network.

Revision ID: 077
Revises: 076
"""

from alembic import op

revision = "077"
down_revision = "076"
branch_labels = None
depends_on = None

# Only what a run needs: no name, no agents, no key.
READ = dict(
    checks="id, tenant_id, kind, target, port, options, interval_s, timeout_s, from_server, enabled",
    vpn_config="tenant_id, subnet, is_enabled",
)


def upgrade():
    for table, columns in READ.items():
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO poller_user")
        # The role bypasses row security today. The policy keeps reads working if it stops.
        op.execute(f"CREATE POLICY poller_reads ON {table} FOR SELECT TO poller_user USING (true)")


def downgrade():
    for table, columns in READ.items():
        op.execute(f"DROP POLICY poller_reads ON {table}")
        op.execute(f"REVOKE SELECT ({columns}) ON {table} FROM poller_user")
