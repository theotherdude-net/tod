"""Let the service role store interface links.

Revision ID: 073
Revises: 072
"""

from alembic import op

revision = "073"
down_revision = "072"
branch_labels = None
depends_on = None


def upgrade():
    # The consumer that stores polled interfaces runs as tod_service. 071 granted it nothing.
    op.execute("GRANT SELECT, INSERT, UPDATE ON flow_interfaces TO tod_service")


def downgrade():
    op.execute("REVOKE ALL ON flow_interfaces FROM tod_service")
