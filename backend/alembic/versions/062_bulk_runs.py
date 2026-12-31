"""Durable operator jobs and per-device checkpoints."""

from alembic import op

revision = "062"
down_revision = "061"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE bulk_runs (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
        kind text NOT NULL, payload text NOT NULL, impact jsonb NOT NULL,
        state text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE (tenant_id,id))""")
    op.execute("""CREATE TABLE bulk_steps (
        tenant_id uuid NOT NULL, run_id uuid NOT NULL, position int NOT NULL,
        device_id uuid NOT NULL, hostname text NOT NULL, state text NOT NULL,
        evidence text, PRIMARY KEY(run_id,position), UNIQUE(run_id,device_id),
        FOREIGN KEY(tenant_id,run_id) REFERENCES bulk_runs(tenant_id,id) ON DELETE CASCADE)""")
    op.execute("CREATE INDEX bulk_owner ON bulk_runs(tenant_id,user_id,created_at DESC)")
    op.execute("CREATE INDEX bulk_queue ON bulk_runs(state,updated_at)")
    for table in ("bulk_runs", "bulk_steps"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY bulk_tenant ON {table}
            USING (tenant_id::text=current_setting('app.current_tenant',true))
            WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true))""")
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC, app_user, poller_user, tod_service")
        op.execute(f"GRANT SELECT,INSERT,UPDATE ON {table} TO app_user,tod_service")
        op.execute(f"GRANT DELETE ON {table} TO tod_service")


def downgrade():
    op.drop_table("bulk_steps")
    op.drop_table("bulk_runs")
