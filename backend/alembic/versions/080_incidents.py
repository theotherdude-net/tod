"""Incidents: the alerts that belong to one event, and what people did about it.

Downgrading removes the three tables and every incident in them. Alerts and their notes stay.

Revision ID: 080
Revises: 079
"""

from alembic import op

revision = "080"
down_revision = "079"
branch_labels = None
depends_on = None

TENANT = """CREATE POLICY tenant_isolation ON {table} TO app_user
    USING (tenant_id::text=current_setting('app.current_tenant',true))
    WITH CHECK (tenant_id::text=current_setting('app.current_tenant',true){also})"""


# A signed-in person adds only under their own name, which the API sets for the transaction.
ACTOR = " AND actor_id::text=current_setting('app.current_user',true)"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # No expiry: an incident is kept until its organization is removed.
    op.execute("""CREATE TABLE incidents (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        opened_at timestamptz NOT NULL DEFAULT now(),
        last_activity_at timestamptz NOT NULL DEFAULT now(),
        closed_at timestamptz,
        state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','recovered','closed')),
        title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
        root_device_id uuid,
        verdict jsonb CHECK (octet_length(verdict::text) <= 8192),
        rule_version integer NOT NULL,
        signature text[] NOT NULL DEFAULT '{}' CHECK (cardinality(signature) <= 12),
        touched_by_operator boolean NOT NULL DEFAULT false,
        UNIQUE (tenant_id,id),
        CHECK ((state='closed') = (closed_at IS NOT NULL)),
        FOREIGN KEY (tenant_id,root_device_id) REFERENCES devices(tenant_id,id)
            ON DELETE SET NULL (root_device_id)
    )""")
    # The sweep asks every few seconds whether any incident is still open or quiet.
    op.execute("CREATE INDEX incidents_live ON incidents(tenant_id) WHERE state <> 'closed'")
    # One alert is in one incident. attached_by is empty when the sweep attached it.
    op.execute("""CREATE TABLE incident_alerts (
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        incident_id uuid NOT NULL,
        alert_id uuid NOT NULL REFERENCES alert_events(id) ON DELETE CASCADE,
        role text NOT NULL CHECK (role IN ('trigger','symptom','related')),
        reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 200),
        attached_by uuid REFERENCES users(id) ON DELETE SET NULL,
        at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id,alert_id),
        FOREIGN KEY (tenant_id,incident_id) REFERENCES incidents(tenant_id,id) ON DELETE CASCADE
    )""")
    op.execute("CREATE INDEX incident_alerts_incident ON incident_alerts(tenant_id,incident_id)")
    # The incident's organization is held by the foreign key above. The alert's is held here,
    # for every role: alerts have no key on organization and ID for a foreign key to use.
    op.execute("""CREATE FUNCTION incident_alert_owner() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF NOT EXISTS (SELECT FROM public.alert_events a
                           WHERE a.id=NEW.alert_id AND a.tenant_id=NEW.tenant_id) THEN
                RAISE EXCEPTION 'The alert belongs to another organization'
                    USING ERRCODE='integrity_constraint_violation';
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION incident_alert_owner() FROM PUBLIC")
    op.execute("""CREATE TRIGGER incident_alert_owner BEFORE INSERT OR UPDATE ON incident_alerts
        FOR EACH ROW EXECUTE FUNCTION incident_alert_owner()""")
    # The newest attachment tells the sweep how far back an unattached alert can still be.
    op.execute("CREATE INDEX incident_alerts_at ON incident_alerts(at)")
    # Append only. The person may later be removed; what they did stays on record.
    # A row with no person was written by the system, and only under these names.
    op.execute("""CREATE TABLE incident_actions (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        incident_id uuid NOT NULL,
        actor_id uuid,
        action text NOT NULL CHECK (char_length(action) BETWEEN 1 AND 50),
        detail jsonb NOT NULL DEFAULT '{}' CHECK (octet_length(detail::text) <= 4096),
        at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT incident_actions_actor CHECK (
            actor_id IS NOT NULL OR action IN ('level_changed','level_changes_not_recorded')),
        FOREIGN KEY (tenant_id,incident_id) REFERENCES incidents(tenant_id,id) ON DELETE CASCADE
    )""")
    op.execute(
        "CREATE INDEX incident_actions_incident ON incident_actions(tenant_id,incident_id,at)"
    )
    for table, people in (
        ("incidents", "SELECT"),
        ("incident_alerts", "SELECT"),
        ("incident_actions", "SELECT, INSERT"),
    ):
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC,app_user,poller_user,tod_service")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(TENANT.format(table=table, also=ACTOR if table == "incident_actions" else ""))
        op.execute(f"GRANT {people} ON {table} TO app_user")
    # The sweep runs as the service role. It never rewrites or removes an attachment.
    op.execute("GRANT SELECT, INSERT, UPDATE ON incidents TO tod_service")
    op.execute("GRANT SELECT, INSERT ON incident_alerts TO tod_service")
    op.execute("GRANT INSERT ON incident_actions TO tod_service")
    # The sweep asks for alerts newer than its last attachment, in every organization at once.
    # The existing index leads with the organization and would be read from end to end.
    # Built inside the upgrade's transaction: while it is built and until the upgrade commits,
    # alerts can be read but new and changed alerts wait.
    op.execute("CREATE INDEX alert_events_fired ON alert_events(fired_at)")
    # Alerts firing now get incidents: one for each device, its oldest alert as the trigger.
    # Alerts that already ended keep their history pages and get none. An alert raised in a
    # maintenance window that has not ended is not an open incident; the sweep keeps that true.
    op.execute("""
        WITH firing AS (
            SELECT a.id,a.tenant_id,a.device_id,a.fired_at,
                   left(coalesce(nullif(a.message,''),a.metric,'Alert'),200) AS title,
                   coalesce(a.maintenance_end > now(),false) AS held,
                   row_number() OVER (PARTITION BY a.tenant_id,a.device_id
                                      ORDER BY a.fired_at,a.id) AS n
            FROM alert_events a JOIN devices d ON d.id=a.device_id AND d.tenant_id=a.tenant_id
            WHERE a.status IN ('firing','flapping') AND a.resolved_at IS NULL
        ), opened AS (
            INSERT INTO incidents
                (tenant_id,opened_at,last_activity_at,state,title,root_device_id,rule_version)
            SELECT f.tenant_id,f.fired_at,g.last,CASE WHEN g.held THEN 'recovered' ELSE 'open' END,
                   f.title,f.device_id,1
            FROM firing f JOIN (
                SELECT tenant_id,device_id,max(fired_at) AS last,bool_and(held) AS held
                FROM firing GROUP BY tenant_id,device_id
            ) g USING (tenant_id,device_id)
            WHERE f.n=1
            RETURNING id,tenant_id,root_device_id
        )
        INSERT INTO incident_alerts (tenant_id,incident_id,alert_id,role,reason)
        SELECT f.tenant_id,o.id,f.id,
               CASE WHEN f.n=1 THEN 'trigger' ELSE 'related' END,
               CASE WHEN f.n=1 THEN 'first' ELSE 'same_device' END
        FROM firing f JOIN opened o ON o.tenant_id=f.tenant_id AND o.root_device_id=f.device_id
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP INDEX alert_events_fired")
    for table in ("incident_actions", "incident_alerts", "incidents"):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION incident_alert_owner()")
