"""Optional user-verified passkeys. Only the authentication service reads these rows."""

from alembic import op

revision = "087"
down_revision = "086"
branch_labels = None
depends_on = None

TABLES = ("account_passkeys", "mfa_recovery_codes", "organization_mfa")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE account_passkeys (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name varchar(60) NOT NULL,
            rp_id varchar(253) NOT NULL,
            credential_id bytea NOT NULL UNIQUE CHECK (octet_length(credential_id) BETWEEN 1 AND 1023),
            public_key bytea NOT NULL CHECK (octet_length(public_key) BETWEEN 1 AND 4096),
            sign_count bigint NOT NULL CHECK (sign_count BETWEEN 0 AND 4294967295),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX account_passkeys_by_user ON account_passkeys (user_id)")
    op.execute("""
        CREATE TABLE mfa_recovery_codes (
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            digest bytea NOT NULL CHECK (octet_length(digest) = 32),
            PRIMARY KEY (user_id, digest)
        )
    """)
    op.execute("""
        CREATE TABLE organization_mfa (
            tenant_id uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
            policy text NOT NULL CHECK (policy IN ('privileged', 'everyone'))
        )
    """)
    # These are identity records, including portal accounts without an organization.
    # Force RLS with no client policy. The existing service role owns the login boundary.
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC, app_user, poller_user, tod_service")
        op.execute(f"GRANT SELECT, INSERT, DELETE ON {table} TO tod_service")
    op.execute("GRANT UPDATE (sign_count) ON account_passkeys TO tod_service")
    op.execute("GRANT UPDATE (policy) ON organization_mfa TO tod_service")


def downgrade() -> None:
    # A binary without this login boundary must never silently discard an enrollment.
    for table in TABLES:
        op.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
        op.execute(f"""
            DO $$ BEGIN
                IF EXISTS (SELECT FROM {table}) THEN
                    RAISE EXCEPTION 'Active MFA data prevents downgrade. Restore a pre-MFA backup.';
                END IF;
            END $$
        """)
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
