"""Flow minutes and what each exporter last reported about itself."""

from alembic import op

revision = "070"
down_revision = "069"
branch_labels = None
depends_on = None

GAP = "record_event_gap(uuid,bigint,text,timestamptz,timestamptz,integer,text)"
EXPIRE = "drop_expired_telemetry(timestamptz)"


def gap(sources):
    return f"""CREATE OR REPLACE FUNCTION {GAP}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF $4 IS NULL OR $5 IS NULL OR $5 < $4 OR $6 IS NULL OR $6 NOT BETWEEN 1 AND 256
               OR $7 IS NULL OR $7 NOT IN ('stale','invalid')
               OR ($3 IS NOT NULL AND $3 NOT IN ({sources})) THEN
                RAISE EXCEPTION 'Invalid event gap';
            END IF;
            INSERT INTO public.ingest_gaps
              (kind,poller_instance,tenant_id,device_id,stream,started_at,ended_at,dropped_samples,reason)
            SELECT 'consumer_drop','main',b.tenant_id,b.device_id,$3,$4,$5,$6,$7
              FROM (SELECT) one LEFT JOIN LATERAL (
                  SELECT tenant_id,device_id FROM public.telemetry_active_bindings
                  WHERE id=$1 AND revision=$2 AND collector='main' AND protocol=$3
              ) b ON true;
        END $$"""


def expire(flows):
    return f"""CREATE OR REPLACE FUNCTION {EXPIRE}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE cutoff timestamptz := least($1, statement_timestamp() - interval '90 days');
        BEGIN
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE source IN ('syslog','trap') AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.telemetry_events'::regclass, older_than => cutoff);
            END IF;{flows}
        END $$"""


COLLECTOR_GAP = "record_collector_gap(timestamptz,timestamptz,jsonb)"


def collector_gap(more):
    return f"""CREATE OR REPLACE FUNCTION {COLLECTOR_GAP}
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF $1 IS NULL OR $2 < $1 THEN RAISE EXCEPTION 'Invalid interval'; END IF;
            IF $3 IS NULL THEN
                INSERT INTO public.ingest_gaps AS gap
                  (kind,poller_instance,started_at,ended_at,dropped_samples,reason)
                VALUES ('collector_outage','main',$1,$2,NULL,'Collector coverage unknown')
                ON CONFLICT (started_at) WHERE kind='collector_outage' AND poller_instance='main'
                DO UPDATE SET ended_at=excluded.ended_at
                WHERE gap.ended_at IS NULL AND excluded.ended_at IS NOT NULL;
                RETURN;
            END IF;
            IF $2 IS NULL OR jsonb_array_length($3)>256 THEN
                RAISE EXCEPTION 'Invalid drop report';
            END IF;
            INSERT INTO public.ingest_gaps
              (kind,poller_instance,tenant_id,device_id,stream,started_at,ended_at,dropped_samples,reason)
            SELECT 'collector_drop','main',b.tenant_id,b.device_id,d.source,$1,$2,d.count,d.reason
              FROM jsonb_to_recordset($3) d(binding_id uuid,revision bigint,source text,reason text,count integer)
              LEFT JOIN LATERAL (
                  SELECT tenant_id,device_id FROM public.telemetry_active_bindings
                  WHERE id=d.binding_id AND enabled AND revision=d.revision
                    AND collector='main' AND protocol=d.source FOR SHARE
              ) b ON true
              WHERE d.count>0 AND d.source IN ('syslog','trap','flow')
                AND d.reason IN ('overload','oversize','socket','rate_limit','byte_limit',
                    'invalid','shutdown','publish_failed','overflow','unsupported_inform'{more});
        END $$"""


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # A row without addresses holds what did not fit in the minute's top keys.
    # Rows go with their device: no flow question can be asked without one.
    op.execute("""CREATE TABLE flow_minutes (
        minute timestamptz NOT NULL CHECK (date_trunc('minute',minute AT TIME ZONE 'UTC') = minute AT TIME ZONE 'UTC'),
        batch_id uuid NOT NULL, seq integer NOT NULL CHECK (seq BETWEEN 0 AND 1000),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        site_id uuid, device_id uuid NOT NULL,
        binding_id uuid NOT NULL, binding_revision bigint NOT NULL CHECK (binding_revision > 0),
        in_if bigint NOT NULL CHECK (in_if BETWEEN 0 AND 4294967295),
        out_if bigint NOT NULL CHECK (out_if BETWEEN 0 AND 4294967295),
        src inet, dst inet, CHECK ((src IS NULL) = (dst IS NULL)),
        proto smallint NOT NULL CHECK (proto BETWEEN 0 AND 255),
        service_port integer NOT NULL CHECK (service_port BETWEEN 0 AND 65535),
        app varchar(64) NOT NULL DEFAULT '',
        app_source text NOT NULL DEFAULT '' CHECK (app_source IN ('','port','exporter')),
        bytes bigint NOT NULL CHECK (bytes >= 0), packets bigint NOT NULL CHECK (packets >= 0),
        bytes_estimated bigint CHECK (bytes_estimated >= 0),
        time_estimated boolean NOT NULL DEFAULT false,
        PRIMARY KEY (minute,batch_id,seq),
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE,
        FOREIGN KEY (tenant_id,site_id) REFERENCES sites(tenant_id,id) ON DELETE SET NULL (site_id)
    )""")
    op.execute("""SELECT create_hypertable('flow_minutes','minute',
        chunk_time_interval => interval '1 day', create_default_indexes => false)""")
    op.execute("CREATE INDEX flow_device_minute ON flow_minutes(tenant_id,device_id,minute DESC)")
    # What an exporter said about itself in each minute it sent anything, so a
    # reply can state the loss inside the window that was asked for.
    op.execute("""CREATE TABLE flow_exporters (
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        device_id uuid NOT NULL,
        minute timestamptz NOT NULL CHECK (date_trunc('minute',minute AT TIME ZONE 'UTC') = minute AT TIME ZONE 'UTC'),
        version text NOT NULL CHECK (version IN ('','netflow5','netflow9','ipfix','sflow5')),
        rate double precision CHECK (rate > 0),
        rate_source text NOT NULL DEFAULT '' CHECK (rate_source IN ('','exporter','operator','unsampled')),
        last_seen timestamptz NOT NULL,
        missing_packets bigint NOT NULL DEFAULT 0 CHECK (missing_packets >= 0),
        missing_flows bigint NOT NULL DEFAULT 0 CHECK (missing_flows >= 0),
        awaiting_template bigint NOT NULL DEFAULT 0 CHECK (awaiting_template >= 0),
        unusable bigint NOT NULL DEFAULT 0 CHECK (unusable >= 0),
        datagrams bigint NOT NULL DEFAULT 0 CHECK (datagrams >= 0),
        PRIMARY KEY (tenant_id,device_id,minute),
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
    )""")
    for table in ("flow_minutes", "flow_exporters"):
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC,app_user,poller_user,tod_service")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_isolation ON {table} TO app_user
            USING (tenant_id::text=current_setting('app.current_tenant',true))
            WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true))""")
        op.execute(f"GRANT SELECT ON {table} TO app_user")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO tod_service")
    op.execute(gap("'syslog','trap','flow'"))
    # Flows stored without their addresses: past the exporter's share, or the whole table full.
    op.execute(collector_gap(",'key_share','key_table'"))
    op.execute(
        expire("""
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE source='flow' AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.flow_minutes'::regclass, older_than => cutoff);
                DELETE FROM public.flow_exporters WHERE minute < cutoff;
            END IF;""")
    )


def downgrade():
    op.execute(collector_gap(""))
    op.execute(expire(""))
    op.execute(gap("'syslog','trap'"))
    op.execute("DROP TABLE flow_exporters")
    op.execute("DROP TABLE flow_minutes")
