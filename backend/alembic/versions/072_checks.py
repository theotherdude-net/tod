"""Service checks, their results, and interface health samples.

Revision ID: 072
Revises: 071
"""

from alembic import op

revision = "072"
down_revision = "071"
branch_labels = None
depends_on = None

TENANT = """CREATE POLICY tenant_isolation ON {table} TO app_user
    USING (tenant_id::text=current_setting('app.current_tenant',true))
    WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true))"""


def upgrade():
    op.execute("""CREATE TABLE checks (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
        kind text NOT NULL CHECK (kind IN ('ping','traceroute','dns','http','tcp','certificate')),
        target text NOT NULL CHECK (char_length(target) BETWEEN 1 AND 2048),
        port integer CHECK (port BETWEEN 1 AND 65535),
        options jsonb NOT NULL DEFAULT '{}' CHECK (octet_length(options::text) <= 2048),
        interval_s integer NOT NULL DEFAULT 60 CHECK (interval_s BETWEEN 30 AND 3600),
        timeout_s integer NOT NULL DEFAULT 5 CHECK (timeout_s BETWEEN 1 AND 10),
        from_server boolean NOT NULL DEFAULT true,
        agents uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(agents) <= 20),
        failing_after integer NOT NULL DEFAULT 2 CHECK (failing_after BETWEEN 1 AND 10),
        min_vantages integer NOT NULL DEFAULT 1,
        device_id uuid,
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id,name),
        UNIQUE (tenant_id,id),
        CHECK (from_server OR cardinality(agents) > 0),
        CHECK (min_vantages BETWEEN 1 AND cardinality(agents) + from_server::int),
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id)
            ON DELETE SET NULL (device_id)
    )""")
    op.execute("CREATE INDEX checks_agents ON checks USING gin(agents)")
    # error and unsupported mean the place could not run the check, never that the target failed.
    op.execute("""CREATE TABLE check_results (
        at timestamptz NOT NULL,
        id uuid NOT NULL DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        check_id uuid NOT NULL,
        vantage_id uuid,
        state text NOT NULL CHECK (state IN ('ok','fail','error','unsupported')),
        latency_ms real CHECK (latency_ms >= 0),
        loss_pct real CHECK (loss_pct BETWEEN 0 AND 100),
        detail jsonb NOT NULL DEFAULT '{}' CHECK (octet_length(detail::text) <= 4096),
        PRIMARY KEY (at,id),
        FOREIGN KEY (tenant_id,check_id) REFERENCES checks(tenant_id,id) ON DELETE CASCADE
    )""")
    op.execute("""SELECT create_hypertable('check_results','at',
        chunk_time_interval => interval '1 day', create_default_indexes => false)""")
    op.execute("CREATE INDEX check_results_latest ON check_results(tenant_id,check_id,at DESC)")
    op.execute("SELECT add_retention_policy('check_results', INTERVAL '30 days')")
    # Every reading is nullable: a platform that lacks a field leaves it empty.
    op.execute("""CREATE TABLE interface_health (
        time timestamptz NOT NULL,
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        device_id uuid NOT NULL,
        interface text NOT NULL,
        oper_up boolean,
        speed_mbps bigint,
        duplex text,
        rx_errors bigint,
        tx_errors bigint,
        fcs_errors bigint,
        rx_drops bigint,
        tx_drops bigint,
        link_downs bigint,
        last_change timestamptz,
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
    )""")
    op.execute("""SELECT create_hypertable('interface_health','time',
        chunk_time_interval => interval '1 day', create_default_indexes => false)""")
    op.execute(
        "CREATE INDEX interface_health_device ON interface_health(tenant_id,device_id,time DESC)"
    )
    op.execute("SELECT add_retention_policy('interface_health', INTERVAL '90 days')")
    for table, people in (
        ("checks", "SELECT, INSERT, UPDATE, DELETE"),
        ("check_results", "SELECT"),
        ("interface_health", "SELECT"),
    ):
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC,app_user,poller_user,tod_service")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(TENANT.format(table=table))
        op.execute(f"GRANT {people} ON {table} TO app_user")
    op.execute("GRANT SELECT ON checks TO tod_service")
    op.execute("GRANT SELECT, INSERT ON check_results TO tod_service")
    op.execute("GRANT SELECT, INSERT ON interface_health TO tod_service")


def downgrade():
    for table in ("interface_health", "check_results", "checks"):
        op.execute(f"DROP TABLE {table}")
