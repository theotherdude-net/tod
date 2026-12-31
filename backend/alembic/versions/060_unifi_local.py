"""Switch managed UniFi connections without replacing site or device identities."""

from alembic import op

revision = "060"
down_revision = "059"
branch_labels = depends_on = None


def upgrade():
    op.execute("""ALTER TABLE unifi_sites
        ALTER COLUMN console_id DROP NOT NULL,
        ADD COLUMN local_ip inet,
        ADD COLUMN tls_name text,
        ADD COLUMN ca_pem text,
        ADD CONSTRAINT unifi_transport CHECK (
            (console_id IS NULL AND local_ip IS NOT NULL) OR
            (console_id IS NOT NULL AND local_ip IS NULL AND tls_name IS NULL AND ca_pem IS NULL)),
        ADD CONSTRAINT unifi_local_site UNIQUE(local_ip,site_id)""")
    op.execute("""GRANT UPDATE(console_id,local_ip,tls_name,ca_pem,encrypted_key)
                  ON unifi_sites TO tod_service""")


def downgrade():
    op.execute("""ALTER TABLE unifi_sites ALTER COLUMN console_id SET NOT NULL""")
    op.execute("""REVOKE UPDATE(console_id,local_ip,tls_name,ca_pem,encrypted_key)
                  ON unifi_sites FROM tod_service""")
    op.execute("""ALTER TABLE unifi_sites DROP COLUMN local_ip, DROP COLUMN tls_name,
                  DROP COLUMN ca_pem""")
