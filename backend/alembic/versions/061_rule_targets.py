"""Keep alert scopes explicit even if inventory changes."""

from alembic import op
import sqlalchemy as sa

revision = "061"
down_revision = "060"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE alert_rules
          ADD COLUMN site_id uuid REFERENCES sites(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
          ADD COLUMN tag_id uuid REFERENCES device_tags(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
          ADD CONSTRAINT alert_rule_scope CHECK (
            (site_id IS NULL AND tag_id IS NULL)
            OR num_nonnulls(device_id, group_id, site_id, tag_id) = 1)
    """)


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT FROM alert_rules WHERE site_id IS NOT NULL OR tag_id IS NOT NULL)"
        )
    ):
        raise RuntimeError("Reassign site and tag rules before downgrading")
    op.execute("ALTER TABLE alert_rules DROP COLUMN site_id, DROP COLUMN tag_id")
