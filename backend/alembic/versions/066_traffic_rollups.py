"""Closed interface windows. Late samples invalidate the complete window."""

from alembic import op

revision = "066"
down_revision = "065"
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE TABLE traffic_windows (bucket timestamptz PRIMARY KEY)")
    op.execute("""
        CREATE TABLE interface_rollups (
            bucket timestamptz REFERENCES traffic_windows ON DELETE CASCADE,
            tenant_id uuid NOT NULL, device_id uuid NOT NULL, interface text NOT NULL,
            t0 timestamptz NOT NULL, rx0 bigint, tx0 bigint,
            t1 timestamptz NOT NULL, rx1 bigint, tx1 bigint,
            peak double precision,
            rx_sum numeric, rx_count integer, rx_max bigint,
            tx_sum numeric, tx_count integer, tx_max bigint,
            PRIMARY KEY (tenant_id,device_id,bucket,interface)
        )
    """)
    op.execute("CREATE INDEX interface_rollups_expiry ON interface_rollups(bucket)")
    op.execute("ALTER TABLE interface_rollups ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE interface_rollups FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY rollup_owner ON interface_rollups
        USING (tenant_id::text = current_setting('app.current_tenant', true))""")
    op.execute("REVOKE ALL ON interface_rollups, traffic_windows FROM PUBLIC, app_user")
    op.execute("GRANT SELECT ON interface_rollups, traffic_windows TO app_user")
    op.execute("GRANT SELECT, INSERT, DELETE ON interface_rollups, traffic_windows TO tod_service")
    op.execute("""
        CREATE OR REPLACE FUNCTION invalidate_traffic_window() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE b timestamptz;
        BEGIN
            FOR b IN SELECT DISTINCT date_bin('15 minutes', t, '2000-01-01Z'::timestamptz)
                     FROM (VALUES (OLD.time), (NEW.time)) AS changes(t)
                     WHERE t IS NOT NULL ORDER BY 1
            LOOP
                PERFORM pg_advisory_xact_lock_shared(916066, floor(extract(epoch FROM b)/900)::int);
                IF b + interval '16 minutes' <= clock_timestamp() THEN
                    DELETE FROM public.traffic_windows WHERE bucket=b;
                END IF;
            END LOOP;
            RETURN NULL;
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION invalidate_traffic_window() FROM PUBLIC")
    op.execute("""
        CREATE TRIGGER invalidate_traffic AFTER INSERT OR UPDATE OR DELETE ON interface_metrics
        FOR EACH ROW EXECUTE FUNCTION invalidate_traffic_window()
    """)


def downgrade():
    op.execute("DROP TRIGGER invalidate_traffic ON interface_metrics")
    op.execute("DROP FUNCTION invalidate_traffic_window()")
    op.execute("DROP TABLE interface_rollups, traffic_windows")
