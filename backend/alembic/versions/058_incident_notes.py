"""Organization notes linked to an incident, with explicit evidence sharing."""

from alembic import op

revision = "058"
down_revision = "057"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE incident_notes (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        alert_id uuid NOT NULL REFERENCES alert_events(id) ON DELETE CASCADE,
        author_id uuid REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        body varchar(500) NOT NULL,
        resolution boolean NOT NULL DEFAULT false,
        share_evidence boolean NOT NULL DEFAULT false
    )""")
    op.execute(
        "CREATE INDEX incident_notes_lookup ON incident_notes(tenant_id,alert_id,created_at DESC)"
    )
    op.execute("ALTER TABLE incident_notes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE incident_notes FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY incident_notes_owner ON incident_notes
        USING (tenant_id::text=current_setting('app.current_tenant',true))
        WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true)
          AND EXISTS (SELECT FROM alert_events a WHERE a.id=alert_id AND a.tenant_id=incident_notes.tenant_id))""")
    op.execute("REVOKE ALL ON incident_notes FROM PUBLIC, app_user,poller_user,tod_service")
    op.execute("GRANT SELECT,INSERT,DELETE ON incident_notes TO app_user")


def downgrade():
    op.drop_table("incident_notes")
