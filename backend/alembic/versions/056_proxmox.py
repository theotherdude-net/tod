"""Managed Proxmox clusters and explicitly enrolled resources."""

from alembic import op

revision = "056"
down_revision = "055"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE proxmox_sites (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        origin text NOT NULL UNIQUE, label text NOT NULL, encrypted_key text NOT NULL, ca_pem text
    )""")
    op.execute("REVOKE ALL ON proxmox_sites FROM PUBLIC, app_user, poller_user, tod_service")
    op.execute("GRANT SELECT, INSERT, DELETE ON proxmox_sites TO tod_service")
    op.execute("""ALTER TABLE devices ADD COLUMN proxmox_id uuid, ADD COLUMN proxmox_source_id uuid,
    ADD COLUMN proxmox_alerts boolean NOT NULL DEFAULT false, ADD COLUMN proxmox_seen timestamptz,
    ADD CONSTRAINT proxmox_link UNIQUE(tenant_id,proxmox_id,proxmox_source_id),
    ADD CONSTRAINT proxmox_pair CHECK (
    (device_type='proxmox' AND proxmox_id IS NOT NULL AND proxmox_source_id IS NOT NULL
    AND ip_address='' AND credential_profile_id IS NULL AND snmp_profile_id IS NULL
    AND encrypted_credentials IS NULL AND encrypted_credentials_transit IS NULL)
    OR (device_type <> 'proxmox' AND proxmox_id IS NULL AND proxmox_source_id IS NULL))""")


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM devices WHERE device_type='proxmox')
    THEN RAISE EXCEPTION 'Remove Proxmox fleet entries before downgrading'; END IF; END $$""")
    op.execute("""ALTER TABLE devices DROP COLUMN proxmox_id, DROP COLUMN proxmox_source_id,
    DROP COLUMN proxmox_alerts, DROP COLUMN proxmox_seen""")
    op.drop_table("proxmox_sites")
