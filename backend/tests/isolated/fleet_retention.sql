-- Only in the disposable TestFleetSoak database. Use psql with ON_ERROR_STOP.
-- Exercise real retention jobs on backdated chunks without changing the clock.
DO $$
BEGIN
    IF current_database() <> 'scale' OR (SELECT count(*) FROM devices) <> 1000
       OR EXISTS (SELECT FROM devices WHERE tenant_id <> '11111111-1111-4111-8111-111111111111'
                  OR device_type <> 'snmp' OR ip_address::inet NOT BETWEEN '198.18.0.0'::inet AND '198.19.255.255'::inet)
       OR EXISTS (SELECT FROM users) THEN
        RAISE EXCEPTION 'Requires the isolated 1000-device scale fixture';
    END IF;
END $$;

CREATE TEMP TABLE samples AS
SELECT now() - age AS time, id AS device_id, tenant_id
FROM devices CROSS JOIN unnest(ARRAY[interval '120 days', interval '60 days', interval '1 day']) age;

BEGIN;
INSERT INTO health_metrics(time,device_id,tenant_id) SELECT * FROM samples;
INSERT INTO interface_metrics(time,device_id,tenant_id,interface) SELECT *, 'test' FROM samples;
INSERT INTO wireless_metrics(time,device_id,tenant_id,interface) SELECT *, 'test' FROM samples;
INSERT INTO snmp_metrics(time,device_id,tenant_id,metric_name,metric_group,oid)
SELECT *, 'uptime','test','1.3.6.1.2.1.1.3.0' FROM samples;
INSERT INTO rf_monitor_stats(time,device_id,tenant_id,interface) SELECT *, 'test' FROM samples;
INSERT INTO wireless_registrations(time,device_id,tenant_id,interface,mac_address)
SELECT *, 'test','02:00:00:00:00:01' FROM samples;
COMMIT;

CREATE TEMP TABLE targets AS
SELECT job_id, hypertable_name, (config->>'drop_after')::interval AS retention
FROM timescaledb_information.jobs WHERE proc_name='policy_retention'
AND hypertable_schema='public' AND hypertable_name IN ('health_metrics','interface_metrics',
    'wireless_metrics','snmp_metrics','rf_monitor_stats','wireless_registrations');

SELECT format('CALL run_job(%s)',job_id) FROM targets
\gexec

DO $$
DECLARE
    job record;
    kept integer;
    expired integer;
BEGIN
    IF (SELECT count(*) FROM targets) <> 6 THEN
        RAISE EXCEPTION 'Expected six retention jobs';
    END IF;
    FOR job IN SELECT * FROM targets LOOP
        EXECUTE format('SELECT count(*), count(*) FILTER (WHERE time < now() - $1) FROM %I', job.hypertable_name)
            INTO kept, expired USING job.retention;
        RAISE NOTICE '% % kept %, expired %', job.hypertable_name, job.retention, kept, expired;
        IF expired <> 0 OR kept <> (SELECT count(*) FROM samples WHERE time >= now() - job.retention) THEN
            RAISE EXCEPTION 'Unexpected retention for %', job.hypertable_name;
        END IF;
    END LOOP;
END $$;
