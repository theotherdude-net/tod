"""Keep the device SSH login separate from RouterOS API polling."""

from alembic import op

revision = "088"
down_revision = "087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A migration must see all organizations, including those without an active session.
    op.execute("SET LOCAL row_security = off")
    op.execute("""
        ALTER TABLE devices ADD COLUMN ssh_credential_profile_id uuid,
            ADD CONSTRAINT device_ssh_credential_owner
                FOREIGN KEY (tenant_id, ssh_credential_profile_id)
                REFERENCES credential_profiles (tenant_id, id)
                DEFERRABLE INITIALLY DEFERRED,
            ADD CONSTRAINT device_ssh_routeros
                CHECK (ssh_credential_profile_id IS NULL OR device_type = 'routeros')
    """)
    op.execute("""
        CREATE INDEX devices_by_ssh_profile ON devices (tenant_id, ssh_credential_profile_id)
        WHERE ssh_credential_profile_id IS NOT NULL
    """)
    # Move only the old SSH reference. Leave the device's inline API login untouched.
    op.execute("""
        UPDATE devices d SET ssh_credential_profile_id = p.id, credential_profile_id = NULL
        FROM credential_profiles p
        WHERE d.device_type = 'routeros' AND d.tenant_id = p.tenant_id
          AND d.credential_profile_id = p.id AND p.credential_type = 'ssh_key'
    """)


def downgrade() -> None:
    op.execute("SET LOCAL row_security = off")
    op.execute("LOCK TABLE devices IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM devices WHERE ssh_credential_profile_id IS NOT NULL
                       AND credential_profile_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Schema 087 cannot keep both polling and SSH profiles. '
                                'Remove the separate SSH assignments first.';
            END IF;
        END $$
    """)
    op.execute("""
        UPDATE devices SET credential_profile_id = ssh_credential_profile_id
        WHERE ssh_credential_profile_id IS NOT NULL
    """)
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.drop_column("devices", "ssh_credential_profile_id")
