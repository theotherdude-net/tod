"""Bounded source assignments, typed events and collector accounting."""

from alembic import op

revision = "068"
down_revision = "067"
branch_labels = depends_on = None

# The API writes through its existing service login. Tenant reads still require RLS.
GRANTS = {
    "telemetry_bindings": ("SELECT", "SELECT, INSERT, UPDATE, DELETE"),
    "telemetry_events": ("SELECT", "SELECT, INSERT, DELETE"),
    "telemetry_retention": ("SELECT, INSERT, UPDATE", "SELECT"),
    "telemetry_usage": ("SELECT", "SELECT, INSERT, UPDATE, DELETE"),
    "telemetry_unmatched": (None, "SELECT, INSERT, UPDATE, DELETE"),
    "collector_health": (None, "SELECT, INSERT, UPDATE, DELETE"),
}


SERVICE_FUNCTIONS = (
    "record_collector_gap(timestamptz,timestamptz,jsonb)",
    "record_telemetry_eviction(uuid,text,date,integer)",
    "drop_expired_telemetry(timestamptz)",
    "record_agent_gap(uuid,timestamptz,timestamptz,jsonb)",
    "record_event_gap(uuid,bigint,text,timestamptz,timestamptz,integer,text)",
)


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""CREATE TABLE telemetry_bindings (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        site_id uuid, device_id uuid NOT NULL,
        collector varchar(128) NOT NULL CHECK (collector ~ '^[A-Za-z0-9_-]+$'),
        path varchar(128) NOT NULL CHECK (path <> ''),
        listener varchar(128) NOT NULL CHECK (listener <> ''),
        protocol text NOT NULL CHECK (protocol IN ('syslog','trap','flow')),
        address inet NOT NULL CHECK (masklen(address) = CASE family(address) WHEN 4 THEN 32 ELSE 128 END),
        enabled boolean NOT NULL DEFAULT false,
        created_by uuid REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE,
        FOREIGN KEY (tenant_id,site_id) REFERENCES sites(tenant_id,id) ON DELETE CASCADE
    )""")
    op.execute("""CREATE UNIQUE INDEX telemetry_active_source
        ON telemetry_bindings(collector,path,listener,protocol,address) WHERE enabled""")
    op.execute("""CREATE FUNCTION notify_binding_change()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM pg_notify('tod_bindings','');
            RETURN NULL;
        END $$""")
    op.execute("""CREATE TRIGGER notify_binding_change
        AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON telemetry_bindings
        FOR EACH STATEMENT EXECUTE FUNCTION notify_binding_change()""")
    op.execute("""CREATE TABLE telemetry_unmatched (
        address inet NOT NULL, listener varchar(128) NOT NULL, reason varchar(64) NOT NULL,
        count bigint NOT NULL CHECK (count > 0),
        first_seen timestamptz NOT NULL, last_seen timestamptz NOT NULL,
        PRIMARY KEY (address,listener,reason), CHECK (last_seen >= first_seen)
    )""")
    op.execute("""CREATE TABLE collector_health (
        collector varchar(128) NOT NULL, boot_id uuid NOT NULL,
        seq bigint NOT NULL CHECK (seq >= 0), last_seen timestamptz NOT NULL,
        started timestamptz, PRIMARY KEY (collector)
    )""")
    for table, fields, key in (
        (
            "telemetry_retention",
            """
            days smallint NOT NULL CHECK (days BETWEEN 1 AND 90),
            max_bytes bigint NOT NULL DEFAULT 2147483648 CHECK (max_bytes > 0)
        """,
            "tenant_id,source",
        ),
        (
            "telemetry_usage",
            """
            day date NOT NULL, rows bigint NOT NULL CHECK (rows >= 0),
            bytes bigint NOT NULL CHECK (bytes >= 0), evict_before timestamptz
        """,
            "tenant_id,source,day",
        ),
    ):
        op.execute(f"""CREATE TABLE {table} (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            source text NOT NULL CHECK (source IN ('syslog','trap','flow','check','link')),
            {fields}, PRIMARY KEY ({key})
        )""")

    # Keep the receipt identity and binding revision even after assignment removal.
    op.execute("""CREATE TABLE telemetry_events (
        received_at timestamptz NOT NULL, id uuid NOT NULL,
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        site_id uuid, device_id uuid,
        source text NOT NULL CHECK (source IN ('syslog','trap')),
        match text NOT NULL CHECK (match IN ('agent','vpn','bound')),
        binding_id uuid NOT NULL, binding_revision bigint NOT NULL CHECK (binding_revision > 0),
        device_time timestamptz, device_time_text varchar(128), drift_seconds integer,
        severity smallint CHECK (severity BETWEEN 0 AND 7),
        facility smallint CHECK (facility BETWEEN 0 AND 23),
        program varchar(2048), message varchar(2048) NOT NULL,
        truncated boolean NOT NULL DEFAULT false,
        attributes jsonb NOT NULL DEFAULT '{}'
            CHECK (jsonb_typeof(attributes)='object' AND octet_length(attributes::text) <= 8192),
        source_address inet NOT NULL, collector varchar(128) NOT NULL,
        PRIMARY KEY (received_at,id),
        FOREIGN KEY (tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE SET NULL (device_id),
        FOREIGN KEY (tenant_id,site_id) REFERENCES sites(tenant_id,id) ON DELETE SET NULL (site_id)
    )""")
    op.execute("""SELECT create_hypertable('telemetry_events','received_at',
        chunk_time_interval => interval '1 day', create_default_indexes => false)""")
    op.execute("CREATE INDEX telemetry_tenant_time ON telemetry_events(tenant_id,received_at DESC)")
    op.execute(
        "CREATE INDEX telemetry_device_time ON telemetry_events(tenant_id,device_id,received_at DESC)"
    )

    for table, (tenant, service) in GRANTS.items():
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC,app_user,poller_user,tod_service")
        if tenant:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            op.execute(f"""CREATE POLICY tenant_isolation ON {table} TO app_user
                USING (tenant_id::text=current_setting('app.current_tenant',true))
                WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true))""")
            op.execute(f"GRANT {tenant} ON {table} TO app_user")
        op.execute(f"GRANT {service} ON {table} TO tod_service")

    # 055 gave each enrollment an opaque integration identity in site_id. Keep
    # it. Telemetry needs a separate, explicit inventory site in the same tenant.
    op.execute("""ALTER TABLE remote_agents ADD COLUMN inventory_site_id uuid,
        ADD COLUMN event_report uuid,
        ADD COLUMN event_unknown bigint NOT NULL DEFAULT 0,
        ADD COLUMN event_rejected bigint NOT NULL DEFAULT 0,
        ADD FOREIGN KEY (tenant_id,inventory_site_id) REFERENCES sites(tenant_id,id)
            ON DELETE SET NULL (inventory_site_id)""")
    op.execute("""CREATE TRIGGER notify_enrollment_change
        AFTER UPDATE OF targets,inventory_site_id,digest,revoked_at OR DELETE OR TRUNCATE
        ON remote_agents FOR EACH STATEMENT EXECUTE FUNCTION notify_binding_change()""")

    # The snapshot and loss writer must see the same active assignments.
    # Check exact peer addresses, enrolled aliases or pinned agent targets,
    # never a subnet or an address alone.
    op.execute("""CREATE VIEW telemetry_active_bindings WITH (security_invoker=true) AS
        SELECT b.id,b.tenant_id,b.site_id,b.device_id,b.revision,b.collector,
               b.path,b.listener,b.protocol,b.address,b.enabled
        FROM telemetry_bindings b
        WHERE b.enabled AND (b.path='local' OR
          (b.path='agent' AND EXISTS (
            SELECT FROM remote_agents a
            JOIN devices d ON d.tenant_id=a.tenant_id AND d.id=b.device_id
            WHERE a.tenant_id=b.tenant_id AND a.id::text=b.listener
              AND a.digest IS NOT NULL AND a.revoked_at IS NULL
              AND a.inventory_site_id=b.site_id AND d.site_id=b.site_id
              AND a.targets->>(b.device_id::text)=host(b.address)
              AND d.ip_address=host(b.address)
          )) OR
          (b.path='vpn' AND EXISTS (
            SELECT FROM vpn_config v
            JOIN devices d ON d.tenant_id=v.tenant_id AND d.id=b.device_id
            WHERE v.tenant_id=b.tenant_id AND v.is_enabled
              AND b.address <<= v.subnet::inet
              AND b.site_id IS NOT DISTINCT FROM d.site_id
              AND (EXISTS (
                SELECT FROM vpn_peers p
                WHERE p.tenant_id=b.tenant_id AND p.is_enabled AND p.device_id=b.device_id
                  AND split_part(p.assigned_ip,'/',1)=host(b.address)
              ) OR EXISTS (
                SELECT FROM vpn_targets t
                JOIN vpn_peers p ON p.tenant_id=t.tenant_id AND p.id=t.peer_id
                WHERE t.tenant_id=b.tenant_id AND p.is_enabled AND t.device_id=b.device_id
                  AND t.alias=host(b.address)
                  AND (CASE b.protocol WHEN 'flow' THEN 'flows' ELSE 'logs' END)=ANY(t.services)
              ))
          )))""")
    op.execute("REVOKE ALL ON telemetry_active_bindings FROM PUBLIC,app_user,poller_user")
    op.execute("GRANT SELECT ON telemetry_active_bindings TO tod_service")

    # Unknown loss is distinct from a measured zero. Keep the polling default.
    op.execute("ALTER TABLE ingest_gaps ALTER COLUMN dropped_samples DROP NOT NULL")
    op.execute("""ALTER TABLE ingest_gaps ADD CONSTRAINT collector_unknown_count
        CHECK (dropped_samples IS NOT NULL OR kind='collector_outage') NOT VALID""")
    op.execute("""UPDATE ingest_gaps SET dropped_samples=NULL
        WHERE kind='collector_outage' AND dropped_samples=-1""")
    op.execute("""CREATE UNIQUE INDEX collector_outage_start
        ON ingest_gaps(started_at) WHERE kind='collector_outage' AND poller_instance='main'""")
    op.execute("""CREATE FUNCTION record_collector_gap(timestamptz,timestamptz,jsonb)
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
                    'invalid','shutdown','publish_failed','overflow','unsupported_inform');
        END $$""")

    # The service cannot update polling gaps or administer hypertables.
    op.execute("""CREATE UNIQUE INDEX telemetry_daily_eviction
        ON ingest_gaps(tenant_id,stream,started_at) WHERE kind='storage_limit'""")
    op.execute("""CREATE FUNCTION record_telemetry_eviction(uuid,text,date,integer)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF $2 IS NULL OR $2 NOT IN ('syslog','trap') OR $4 NOT BETWEEN 1 AND 10000 OR
               NOT EXISTS (SELECT FROM public.tenants WHERE id=$1) THEN
                RAISE EXCEPTION 'Invalid eviction';
            END IF;
            INSERT INTO public.ingest_gaps AS gap
                (tenant_id,stream,kind,started_at,ended_at,dropped_samples,reason)
            VALUES ($1,$2,'storage_limit',$3::timestamp AT TIME ZONE 'UTC',
                    ($3+1)::timestamp AT TIME ZONE 'UTC',$4,'Storage limit reached')
            ON CONFLICT (tenant_id,stream,started_at) WHERE kind='storage_limit'
            DO UPDATE SET dropped_samples=gap.dropped_samples+excluded.dropped_samples;
        END $$""")
    op.execute("""CREATE FUNCTION drop_expired_telemetry(timestamptz)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE cutoff timestamptz := least($1, statement_timestamp() - interval '90 days');
        BEGIN
            IF NOT EXISTS (SELECT FROM public.telemetry_usage
                           WHERE source IN ('syslog','trap') AND day < (cutoff AT TIME ZONE 'UTC')::date) THEN
                PERFORM public.drop_chunks('public.telemetry_events'::regclass, older_than => cutoff);
            END IF;
        END $$""")
    # Loss an enrolled agent reports about its own queue. The organization
    # comes from the enrollment row, never from the caller.
    op.execute("""CREATE FUNCTION record_agent_gap(uuid,timestamptz,timestamptz,jsonb)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF $2 IS NULL OR $3 IS NULL OR $3 < $2 OR jsonb_array_length($4)>9 THEN
                RAISE EXCEPTION 'Invalid agent loss report';
            END IF;
            INSERT INTO public.ingest_gaps
              (kind,poller_instance,tenant_id,stream,started_at,ended_at,dropped_samples,reason)
            SELECT 'agent_drop','agent:'||a.id,a.tenant_id,d.protocol,$2,$3,d.count,d.reason
              FROM public.remote_agents a,
                   jsonb_to_recordset($4) d(protocol text,reason text,count integer)
              WHERE a.id=$1 AND d.count>0 AND d.protocol IN ('syslog','trap','flow')
                AND d.reason IN ('overflow','overload','oversize');
        END $$""")
    # Batches the API consumer refused. Ownership comes only from an assignment
    # that is still current at that revision. Otherwise the row has no tenant.
    op.execute("""CREATE FUNCTION record_event_gap(uuid,bigint,text,timestamptz,timestamptz,integer,text)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF $4 IS NULL OR $5 IS NULL OR $5 < $4 OR $6 IS NULL OR $6 NOT BETWEEN 1 AND 256
               OR $7 IS NULL OR $7 NOT IN ('stale','invalid')
               OR ($3 IS NOT NULL AND $3 NOT IN ('syslog','trap')) THEN
                RAISE EXCEPTION 'Invalid event gap';
            END IF;
            INSERT INTO public.ingest_gaps
              (kind,poller_instance,tenant_id,device_id,stream,started_at,ended_at,dropped_samples,reason)
            SELECT 'consumer_drop','main',b.tenant_id,b.device_id,$3,$4,$5,$6,$7
              FROM (SELECT) one LEFT JOIN LATERAL (
                  SELECT tenant_id,device_id FROM public.telemetry_active_bindings
                  WHERE id=$1 AND revision=$2 AND collector='main' AND protocol=$3
              ) b ON true;
        END $$""")
    for signature in SERVICE_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO tod_service")


def downgrade():
    for signature in SERVICE_FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP VIEW telemetry_active_bindings")
    op.execute("DROP TRIGGER notify_enrollment_change ON remote_agents")
    op.execute("""ALTER TABLE remote_agents DROP COLUMN inventory_site_id,
        DROP COLUMN event_report, DROP COLUMN event_unknown, DROP COLUMN event_rejected""")
    op.drop_index("collector_outage_start")
    # 067 cannot represent null. Reserve -1 only on our own outage rows and
    # restore null on re-upgrade. Never change existing polling counts.
    op.execute(
        "UPDATE ingest_gaps SET dropped_samples=-1 WHERE kind='collector_outage' AND dropped_samples IS NULL"
    )
    op.execute("ALTER TABLE ingest_gaps DROP CONSTRAINT collector_unknown_count")
    op.execute("ALTER TABLE ingest_gaps ALTER COLUMN dropped_samples SET NOT NULL")
    op.drop_index("telemetry_daily_eviction")
    for table in reversed(GRANTS):
        op.drop_table(table)
    op.execute("DROP FUNCTION notify_binding_change()")
