"""Track open device faults first observed inside suppressing windows."""

from alembic import op

revision = "065"
down_revision = "064"
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE alert_events
        ADD COLUMN maintenance_end timestamptz,
        ADD COLUMN maintenance_due timestamptz,
        ADD COLUMN maintenance_sent uuid[]
    """)
    # Capture at the transition, including writers outside the poller. An
    # existing incident must never become pending just because a window opens.
    op.execute("""
        CREATE FUNCTION tod_maintenance_transition() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE ending timestamptz;
        BEGIN
          IF TG_OP='INSERT' THEN
            IF NEW.status <> 'firing' OR NEW.is_flapping OR NEW.metric IS NULL OR
               NEW.metric IN ('certificate_changed','ssh_host_key_changed') THEN
              RETURN NEW;
            END IF;
          ELSIF OLD.maintenance_end IS NULL OR OLD.status <> 'firing'
                OR NEW.status <> 'resolved' THEN
            RETURN NEW;
          END IF;
          SELECT max(end_at) INTO ending FROM maintenance_windows
          WHERE tenant_id=NEW.tenant_id AND suppress_alerts
            AND start_at <= now() AND end_at > now()
            AND (device_ids='[]'::jsonb OR device_ids @> jsonb_build_array(NEW.device_id::text));
          IF TG_OP='INSERT' AND ending IS NOT NULL THEN
            NEW.maintenance_end := ending;
            NEW.maintenance_due := now();
            NEW.maintenance_sent := '{}';
          ELSIF TG_OP='UPDATE' THEN
            NEW.maintenance_due := CASE WHEN ending IS NULL AND cardinality(OLD.maintenance_sent)>0
                                        THEN now() END;
          END IF;
          RETURN NEW;
        END $$""")
    op.execute("""
        CREATE TRIGGER tod_maintenance_transition BEFORE INSERT OR UPDATE OF status
        ON alert_events FOR EACH ROW EXECUTE FUNCTION tod_maintenance_transition()
    """)
    op.execute("""
        CREATE INDEX alert_events_maintenance_due ON alert_events (maintenance_due)
        WHERE maintenance_due IS NOT NULL
    """)
    op.execute("""
        UPDATE alert_events a SET maintenance_end=m.ending, maintenance_due=now(), maintenance_sent='{}'
        FROM (SELECT e.id,max(w.end_at) AS ending FROM alert_events e
          JOIN maintenance_windows w ON w.tenant_id=e.tenant_id
          WHERE e.status='firing' AND e.resolved_at IS NULL AND NOT e.is_flapping
            AND e.metric NOT IN ('certificate_changed','ssh_host_key_changed')
            AND w.suppress_alerts AND e.fired_at>=greatest(w.created_at,w.start_at,w.updated_at)
            AND now()<w.end_at AND (w.device_ids='[]'::jsonb OR w.device_ids @> jsonb_build_array(e.device_id::text))
          GROUP BY e.id) m WHERE a.id=m.id
    """)


def downgrade():
    op.execute("DROP TRIGGER tod_maintenance_transition ON alert_events")
    op.execute("DROP FUNCTION tod_maintenance_transition()")
    op.execute("""ALTER TABLE alert_events DROP COLUMN maintenance_end,
               DROP COLUMN maintenance_due, DROP COLUMN maintenance_sent""")
