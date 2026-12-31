"""Remove a device's measurements with the device, and an organization's with the organization.

Revision ID: 084
Revises: 083

Eight tables hold an organization's id with no key to the organization: the six measurement
histories, the traffic summaries and the record of lost data. Deleting a device or an
organization left their rows behind, readable by nobody.

The measurement histories are indexed by device, so the rows go when the device row goes,
which deleting an organization also reaches. What has no device goes with the organization.
The service role gains no right to delete history: the two functions run as the schema owner,
only as triggers, and only for the row being deleted. Like the functions of revision 068 they
rely on the schema owner not being subject to row security.

Rows left by earlier deletions are removed from the record of lost data, which never expires.
The other tables are not searched: their leftovers expire with the tables' own retention.
"""

import logging

from alembic import op

revision = "084"
down_revision = "083"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

BY_DEVICE = (
    "interface_metrics",
    "health_metrics",
    "wireless_metrics",
    "wireless_registrations",
    "rf_monitor_stats",
    "snmp_metrics",
)
# Lost-data rows whose organization or device no longer exists. Rows that name neither
# belong to the whole installation and stay.
ORPHANS = {
    "organization": """DELETE FROM ingest_gaps g WHERE g.tenant_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM tenants t WHERE t.id=g.tenant_id)""",
    "device": """DELETE FROM ingest_gaps g WHERE g.device_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM devices d WHERE d.id=g.device_id)""",
}


def remove_orphans(execute):
    """Run each removal through `execute` and return how many rows each removed.

    Return None, and remove nothing, for a role held to row security: it sees no organization
    and no device, so every row would look like a leftover.
    """
    if not execute(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
    ).scalar():
        return None
    return {whose: execute(statement).rowcount for whose, statement in ORPHANS.items()}


def upgrade():
    histories = "\n".join(
        f"            DELETE FROM public.{table} WHERE device_id=OLD.id;" for table in BY_DEVICE
    )
    op.execute(f"""CREATE FUNCTION tod_forget_device() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
{histories}
            DELETE FROM public.interface_rollups
             WHERE tenant_id=OLD.tenant_id AND device_id=OLD.id;
            DELETE FROM public.ingest_gaps WHERE device_id=OLD.id;
            RETURN NULL;
        END $$""")
    op.execute("""CREATE FUNCTION tod_forget_organization() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
            DELETE FROM public.interface_rollups WHERE tenant_id=OLD.id;
            DELETE FROM public.ingest_gaps WHERE tenant_id=OLD.id;
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION tod_forget_device(), tod_forget_organization() FROM PUBLIC")
    op.execute("""CREATE INDEX ingest_gaps_organization ON ingest_gaps(tenant_id)
        WHERE tenant_id IS NOT NULL""")
    op.execute("""CREATE TRIGGER forget_device AFTER DELETE ON devices
        FOR EACH ROW EXECUTE FUNCTION tod_forget_device()""")
    op.execute("""CREATE TRIGGER forget_organization AFTER DELETE ON tenants
        FOR EACH ROW EXECUTE FUNCTION tod_forget_organization()""")
    # A traffic window is rebuilt when a reading inside it changes. Readings removed with
    # their device change nothing for the devices that remain, and their summaries are
    # removed above, so they must not throw away every organization's recent windows.
    op.execute(
        _invalidate("""
            IF TG_OP = 'DELETE' AND NOT EXISTS (
                SELECT 1 FROM public.devices WHERE id=OLD.device_id
            ) THEN
                RETURN NULL;
            END IF;""")
    )
    removed = remove_orphans(op.get_bind().exec_driver_sql)
    if removed is None:
        logger.warning(
            "Lost-data rows of deleted organizations and devices were left in place: "
            "the migration role is held to row security and cannot tell which they are"
        )
    for whose, count in (removed or {}).items():
        logger.info("Removed %d lost-data rows of a deleted %s", count, whose)


def downgrade():
    op.execute(_invalidate(""))
    op.execute("DROP TRIGGER forget_organization ON tenants")
    op.execute("DROP TRIGGER forget_device ON devices")
    op.execute("DROP INDEX ingest_gaps_organization")
    op.execute("DROP FUNCTION tod_forget_organization()")
    op.execute("DROP FUNCTION tod_forget_device()")


def _invalidate(first):
    # The body of revision 066, with `first` ahead of it.
    return f"""
        CREATE OR REPLACE FUNCTION invalidate_traffic_window() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE b timestamptz;
        BEGIN{first}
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
    """
