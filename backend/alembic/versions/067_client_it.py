"""Distinguish named customer IT staff from internal operators."""

from alembic import op

revision = "067"
down_revision = "066"
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE users ADD COLUMN client_it boolean NOT NULL DEFAULT false")
    op.execute("""ALTER TABLE users ADD CONSTRAINT client_it_scope CHECK (
        NOT client_it OR (tenant_id IS NOT NULL AND role IN ('operator','viewer')
        AND length(trim(name)) > 0))""")


def downgrade():
    op.drop_column("users", "client_it")
