"""Let the service role read when the poller was not running.

Revision ID: 082
Revises: 081

Grouping alerts by cause has to know whether the poller itself was away. Those rows belong
to no organization. The role may read the four columns that say so and nothing else: not the
device, the stream, the reason or the poller's name.
"""

from alembic import op

revision = "082"
down_revision = "081"
branch_labels = None
depends_on = None

READ = "tenant_id, kind, started_at, ended_at"


def upgrade():
    op.execute(f"GRANT SELECT ({READ}) ON ingest_gaps TO tod_service")


def downgrade():
    op.execute(f"REVOKE SELECT ({READ}) ON ingest_gaps FROM tod_service")
