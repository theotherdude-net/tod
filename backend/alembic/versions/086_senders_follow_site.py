"""Keep a sender's assignment with its device when the device changes site.

Revision ID: 086
Revises: 085

An assignment holds the site that its logs, traps and flows are stored under. It was copied
when the assignment was made. A device moved later kept the old site on everything new, a
sender behind the VPN stopped being accepted, and removing a site removed the assignments of
its devices.

An agent's assignment is left alone. It counts only while the device is at the agent's own
site, and moving the device is how that ends.

The function runs as the schema owner, like those of revision 068: people who may move a
device may not write assignments.
"""

from alembic import op

revision = "086"
down_revision = "085"
branch_labels = None
depends_on = None

KEY = "telemetry_bindings_tenant_id_site_id_fkey"


def _site_key(action):
    op.execute(f"ALTER TABLE telemetry_bindings DROP CONSTRAINT {KEY}")
    op.execute(f"""ALTER TABLE telemetry_bindings ADD CONSTRAINT {KEY}
        FOREIGN KEY (tenant_id,site_id) REFERENCES sites(tenant_id,id) ON DELETE {action}""")


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    _site_key("SET NULL (site_id)")
    # Ingestion locks assignments in the order of their ID. The first device of a statement
    # locks the organization's the same way, or moving many at once could deadlock with it.
    op.execute("""CREATE FUNCTION senders_follow_site() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM FROM public.telemetry_bindings
                WHERE tenant_id=NEW.tenant_id ORDER BY id FOR NO KEY UPDATE;
            UPDATE public.telemetry_bindings SET site_id=NEW.site_id, revision=revision+1
                WHERE tenant_id=NEW.tenant_id AND device_id=NEW.id AND path <> 'agent'
                  AND site_id IS DISTINCT FROM NEW.site_id;
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION senders_follow_site() FROM PUBLIC")
    op.execute("""CREATE TRIGGER senders_follow_site AFTER UPDATE OF site_id ON devices
        FOR EACH ROW WHEN (OLD.site_id IS DISTINCT FROM NEW.site_id)
        EXECUTE FUNCTION senders_follow_site()""")
    # Devices that were moved before this revision.
    op.execute("""UPDATE telemetry_bindings b SET site_id=d.site_id, revision=b.revision+1
        FROM devices d WHERE d.tenant_id=b.tenant_id AND d.id=b.device_id AND b.path <> 'agent'
          AND b.site_id IS DISTINCT FROM d.site_id""")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER senders_follow_site ON devices")
    op.execute("DROP FUNCTION senders_follow_site()")
    _site_key("CASCADE")
