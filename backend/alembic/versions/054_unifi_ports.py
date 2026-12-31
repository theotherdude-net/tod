"""Link explicitly enrolled SNMP devices to managed UniFi sites."""

from alembic import op

revision = "054"
down_revision = "053"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE unifi_sites ADD CONSTRAINT unifi_site_owner UNIQUE (tenant_id,id)")
    op.execute("""ALTER TABLE devices
        ADD COLUMN unifi_site_id uuid,
        ADD COLUMN unifi_source_id uuid,
        ADD CONSTRAINT unifi_source_pair CHECK ((unifi_site_id IS NULL) = (unifi_source_id IS NULL)),
        ADD CONSTRAINT unifi_device_owner FOREIGN KEY (tenant_id,unifi_site_id)
            REFERENCES unifi_sites(tenant_id,id),
        ADD CONSTRAINT unifi_device_source UNIQUE (unifi_site_id,unifi_source_id)""")


def downgrade():
    op.execute("ALTER TABLE devices DROP COLUMN unifi_site_id, DROP COLUMN unifi_source_id")
    op.execute("ALTER TABLE unifi_sites DROP CONSTRAINT unifi_site_owner")
