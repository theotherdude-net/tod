"""What link health compares, and its three default rules for organizations that exist.

Revision ID: 079
Revises: 078
"""

from alembic import op

revision = "079"
down_revision = "078"
branch_labels = None
depends_on = None

RULES = """('Link Flapping','link_flapping','gte',3),('Link Errors Rising','link_errors_rising','gte',3),
    ('Link Speed Drop','link_speed_drop','gte',10)"""
# The internal System organization has no devices and gets no rules, as in migration 024.
SYSTEM = "t.id <> '00000000-0000-0000-0000-000000000000'"
# New organizations get these when they are created. Warnings, linked to no channel.
SEED = f"""INSERT INTO alert_rules
        (id,tenant_id,name,metric,operator,threshold,duration_polls,severity,enabled,is_default)
    SELECT gen_random_uuid(),t.id,r.name,r.metric,r.operator,r.threshold,1,'warning',true,true
    FROM tenants t, (VALUES {RULES}) r(name,metric,operator,threshold)
    WHERE {SYSTEM}
      AND NOT EXISTS (SELECT FROM alert_rules a WHERE a.tenant_id=t.id AND a.metric=r.metric)"""


def upgrade():
    # A counter that fell after a reboot is unknown, not a spike. Errors are judged against packets.
    # Nothing reads duplex or the time of the last change in this version.
    op.execute("""ALTER TABLE interface_health
        ADD COLUMN uptime_s bigint, ADD COLUMN rx_packets bigint, ADD COLUMN tx_packets bigint,
        DROP COLUMN duplex, DROP COLUMN last_change""")
    op.execute(SEED)


def downgrade():
    op.execute("""DELETE FROM alert_rules WHERE is_default AND metric IN
        ('link_flapping','link_errors_rising','link_speed_drop')""")
    op.execute("""ALTER TABLE interface_health
        DROP COLUMN uptime_s, DROP COLUMN rx_packets, DROP COLUMN tx_packets,
        ADD COLUMN duplex text, ADD COLUMN last_change timestamptz""")
