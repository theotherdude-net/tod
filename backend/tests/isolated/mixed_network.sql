-- Synthetic acceptance fixture for a disposable, migrated database only.
BEGIN;
DO $$
DECLARE
    t uuid;
    gateway uuid;
    ap uuid;
    incident uuid;
    before_id uuid;
    after_id uuid;
    change_id uuid;
    n integer;
BEGIN
    IF EXISTS (SELECT FROM devices) OR EXISTS (SELECT FROM users) THEN
        RAISE EXCEPTION 'Requires an empty test instance';
    END IF;
    FOR n IN 1..2 LOOP
        INSERT INTO tenants(name) VALUES ('Acceptance '||n) RETURNING id INTO t;
        INSERT INTO users(tenant_id,name,email,role,is_active)
        VALUES(t,'Operator','operator'||n||'@example.invalid','operator',true);
        INSERT INTO devices(tenant_id,hostname,ip_address,device_type,model,status,last_seen)
        VALUES(t,'edge','192.0.2.1','snmp','UniFi Gateway',CASE WHEN n=1 THEN 'offline' ELSE 'online' END,now())
        RETURNING id INTO gateway;
        INSERT INTO devices(tenant_id,hostname,ip_address,device_type,model,status,upstream_id,last_seen)
        VALUES(t,'radio','192.0.2.2','snmp','UniFi AP','offline',gateway,now()) RETURNING id INTO ap;
        INSERT INTO devices(tenant_id,hostname,ip_address,device_type,model,status,upstream_id,last_seen)
        SELECT t,'branch-'||i,'192.0.2.'||(10+i),'snmp','MikroTik CHR',CASE WHEN n=1 THEN 'offline' ELSE 'online' END,gateway,now()
        FROM generate_series(1,4) i;
        INSERT INTO alert_events(tenant_id,device_id,status,severity,metric,fired_at,resolved_at)
        VALUES(t,ap,'resolved','warning','radio_loss',now()-interval '30 minutes',now()-interval '20 minutes')
        RETURNING id INTO incident;
        INSERT INTO incident_notes(tenant_id,alert_id,body,resolution,share_evidence)
        VALUES(t,incident,CASE WHEN n=1 THEN 'Replaced cable' ELSE 'Changed channel' END,true,true),
              (t,incident,'Unshared fixture',false,false);
        INSERT INTO alert_events(tenant_id,device_id,status,severity,metric,fired_at)
        VALUES(t,CASE WHEN n=1 THEN gateway ELSE ap END,'firing','critical',
               CASE WHEN n=1 THEN 'uplink_down' ELSE 'radio_fault' END,now());
        INSERT INTO audit_logs(tenant_id,device_id,action,resource_type,resource_id,created_at)
        VALUES(t,ap,'dependency_changed','device',gateway::text,now()-interval '31 minutes'),
              (t,ap,'dependency_changed','device',null,now()-interval '32 minutes'),
              (t,ap,'dependency_changed','device',null,now()-interval '31 days');
        INSERT INTO router_config_snapshots(tenant_id,device_id,config_text,sha256_hash)
        VALUES(t,ap,'fixture old',repeat('a',64)) RETURNING id INTO before_id;
        INSERT INTO router_config_snapshots(tenant_id,device_id,config_text,sha256_hash)
        VALUES(t,ap,'fixture new',repeat('b',64)) RETURNING id INTO after_id;
        INSERT INTO router_config_diffs(tenant_id,device_id,old_snapshot_id,new_snapshot_id,
                                        diff_text,lines_added,lines_removed)
        VALUES(t,ap,before_id,after_id,'hiddenfixture',2,1) RETURNING id INTO change_id;
        INSERT INTO router_config_changes(tenant_id,device_id,diff_id,component,summary,raw_line)
        VALUES(t,ap,change_id,'ip/firewall/filter','hiddenfixture','hiddenfixture'),
              (t,ap,change_id,'hiddenfixture','hiddenfixture','hiddenfixture');
    END LOOP;
END $$;
COMMIT;
