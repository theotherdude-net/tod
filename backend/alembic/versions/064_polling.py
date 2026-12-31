"""Per-device adaptive polling and expiring overrides."""

from alembic import op

revision = "064"
down_revision = "063"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE devices
        ADD COLUMN polling_profile text NOT NULL DEFAULT 'inherit'
          CHECK (polling_profile IN ('inherit','real-time','balanced','low-bandwidth','custom')),
        ADD COLUMN polling_seconds integer CHECK (polling_seconds BETWEEN 10 AND 300),
        ADD COLUMN poll_boost_until timestamptz,
        ADD COLUMN poll_incident_until timestamptz,
        ADD CONSTRAINT polling_custom_seconds CHECK ((polling_profile='custom') = (polling_seconds IS NOT NULL))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE devices DROP COLUMN polling_profile, DROP COLUMN polling_seconds,
        DROP COLUMN poll_boost_until, DROP COLUMN poll_incident_until
    """)
