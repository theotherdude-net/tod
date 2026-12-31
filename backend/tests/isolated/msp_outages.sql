-- Apply once after mixed_network.sql on a disposable test instance only.
BEGIN;
DO $$
DECLARE
    t uuid;
    allowed uuid;
    other uuid;
    n integer;
BEGIN
    IF (SELECT count(*) FROM devices) <> 12 OR (SELECT count(*) FROM users) <> 2 THEN
        RAISE EXCEPTION 'Requires paired acceptance fixture';
    END IF;
    FOR n IN 1..2 LOOP
        SELECT id INTO STRICT t FROM tenants WHERE name='Acceptance '||n;
        INSERT INTO sites(tenant_id,name) VALUES(t,'Office') RETURNING id INTO allowed;
        INSERT INTO sites(tenant_id,name) VALUES(t,'Restricted') RETURNING id INTO other;
        UPDATE devices SET site_id=CASE WHEN hostname='edge' THEN other ELSE allowed END
            WHERE tenant_id=t;
        INSERT INTO alert_events(tenant_id,device_id,status,severity,metric,fired_at)
        SELECT t,d.id,'firing','warning',m,now()
        FROM devices d CROSS JOIN unnest(CASE WHEN n=1 THEN ARRAY[
            'trial1_dns_timeout','trial1_gateway_ping_ok','trial1_external_ip_ok',
            'trial2_ap_poll_missing','trial2_gateway_poll_missing','trial2_agent_heartbeat_lost',
            'trial3_wifi_retry_high','trial3_wired_latency_normal','trial3_radio_noise_high',
            'trial4_backup_failed','trial4_router_reachable','trial4_export_permission_denied']
        ELSE ARRAY[
            'trial1_dns_timeout','trial1_external_ip_timeout','trial1_wan_carrier_lost',
            'trial2_ap_poll_missing','trial2_gateway_poll_ok','trial2_ap_power_off',
            'trial3_wifi_retry_high','trial3_wired_packet_loss','trial3_wan_packet_loss',
            'trial4_backup_failed','trial4_router_no_samples','trial4_agent_no_samples']
        END) m WHERE d.tenant_id=t AND d.hostname='radio';
        INSERT INTO alert_events(tenant_id,device_id,status,severity,metric,fired_at)
        SELECT t,id,'firing','critical','trial_hidden_site',now()
            FROM devices WHERE tenant_id=t AND site_id=other;
    END LOOP;
END $$;
COMMIT;
