"""Track live rollout workers and encrypted template comparisons."""

from alembic import op

revision = "063"
down_revision = "062"
branch_labels = depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE template_push_jobs ADD COLUMN export_diff text, ADD COLUMN heartbeat timestamptz"
    )
    op.execute("ALTER TABLE firmware_upgrade_jobs ADD COLUMN heartbeat timestamptz")


def downgrade():
    op.execute("ALTER TABLE template_push_jobs DROP COLUMN export_diff, DROP COLUMN heartbeat")
    op.execute("ALTER TABLE firmware_upgrade_jobs DROP COLUMN heartbeat")
