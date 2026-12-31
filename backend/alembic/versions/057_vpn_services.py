"""Remember the chosen downstream services and whether TOD owns the rules."""

from alembic import op

revision = "057"
down_revision = "056"
branch_labels = depends_on = None


def upgrade():
    op.execute("""ALTER TABLE vpn_targets
        ADD COLUMN services text[] NOT NULL DEFAULT ARRAY['ping','snmp'],
        ADD COLUMN managed boolean NOT NULL DEFAULT false""")


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM vpn_targets WHERE managed) THEN
            RAISE EXCEPTION 'Remove managed WireGuard rules before downgrading';
        END IF;
    END $$""")
    op.execute("ALTER TABLE vpn_targets DROP COLUMN managed, DROP COLUMN services")
