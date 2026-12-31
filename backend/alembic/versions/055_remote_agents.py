"""Revocable, site-bound remote collectors. Only the service can read digests."""

from alembic import op

revision = "055"
down_revision = "054"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE remote_agents(
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
      site_id uuid NOT NULL DEFAULT gen_random_uuid(),
      label text NOT NULL,
      interval_seconds integer NOT NULL CHECK(interval_seconds BETWEEN 30 AND 3600),
      checks jsonb NOT NULL DEFAULT '[]',
      targets jsonb NOT NULL DEFAULT '{}',
      pairing_digest text UNIQUE, digest text UNIQUE,
      expires_at timestamptz NOT NULL DEFAULT now()+interval '10 minutes',
      last_seen timestamptz, revoked_at timestamptz,
      queued integer NOT NULL DEFAULT 0, dropped integer NOT NULL DEFAULT 0,
      agent_version text, outage boolean NOT NULL DEFAULT false,
      created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX remote_agents_owner ON remote_agents(tenant_id)")
    op.execute("REVOKE ALL ON remote_agents FROM PUBLIC, app_user,poller_user")
    op.execute("GRANT SELECT,INSERT,UPDATE ON remote_agents TO tod_service")


def downgrade():
    op.drop_table("remote_agents")
