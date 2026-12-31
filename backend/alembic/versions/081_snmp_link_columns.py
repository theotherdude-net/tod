"""Built-in SNMP profiles read interface errors, discards and packets, for link health.

Revision ID: 081
Revises: 080

The poller walks ifTable and ifXTable whole and keeps the columns a profile names, so
naming more columns asks a device for nothing more. The new columns are typed "integer",
not as counters: link health works out growth on the server, and a counter type would
also send each one through the poller's own counter state on every poll.

Only the profiles shipped with the product change (no organization, is_system). They
cannot be edited through the API. A column is added only where its OID and its name are
both absent, and nothing else in a profile is touched.

A profile that belongs to an organization is left exactly as it is. It gains the same
readings when its owner adds columns with these names to tables named ifTable and
ifXTable in an "interfaces" poll group. A profile made from selected interfaces, or one
with supplemental ports, reads its ports another way: name and traffic counters only,
and no link health reading at all.
"""

import copy
import json

import sqlalchemy as sa
from alembic import op

revision = "081"
down_revision = "080"
branch_labels = None
depends_on = None

# Table OID and name, then the column number and name of each addition.
COLUMNS = {
    ("1.3.6.1.2.1.2.2", "ifTable"): (
        (11, "ifInUcastPkts"),
        (13, "ifInDiscards"),
        (14, "ifInErrors"),
        (17, "ifOutUcastPkts"),
        (19, "ifOutDiscards"),
        (20, "ifOutErrors"),
    ),
    # SNMP v1 has no 64-bit counters, so the 32-bit packet counts above stay as well.
    ("1.3.6.1.2.1.31.1.1", "ifXTable"): ((7, "ifHCInUcastPkts"), (11, "ifHCOutUcastPkts")),
}
BUILT_IN = "tenant_id IS NULL AND is_system"


def _additions(profile_data):
    """Each interface table of the profile that can take columns, with the columns for it."""
    groups = profile_data.get("poll_groups") if isinstance(profile_data, dict) else None
    group = groups.get("interfaces") if isinstance(groups, dict) else None
    tables = group.get("tables") if isinstance(group, dict) else None
    for table in tables if isinstance(tables, list) else ():
        if not isinstance(table, dict) or not isinstance(table.get("columns"), list):
            continue
        wanted = COLUMNS.get((table.get("oid"), table.get("name")))
        if wanted:
            yield (
                table,
                [
                    {"oid": f"{table['oid']}.1.{number}", "name": name, "type": "integer"}
                    for number, name in wanted
                ],
            )


def with_link_columns(profile_data):
    """The profile with every missing link health column appended. The argument is not changed."""
    changed = copy.deepcopy(profile_data)
    for table, columns in _additions(changed):
        known = [c for c in table["columns"] if isinstance(c, dict)]
        oids, names = {c.get("oid") for c in known}, {c.get("name") for c in known}
        table["columns"] += [c for c in columns if c["oid"] not in oids and c["name"] not in names]
    return changed


def without_link_columns(profile_data):
    """The profile without the columns exactly as this migration adds them."""
    changed = copy.deepcopy(profile_data)
    for table, columns in _additions(changed):
        table["columns"] = [c for c in table["columns"] if c not in columns]
    return changed


def rewrite(connection, change):
    """Apply a change to each built-in profile and store the ones it altered. Returns how many."""
    found = connection.execute(
        sa.text(f"SELECT id, profile_data FROM snmp_profiles WHERE {BUILT_IN} ORDER BY name")
    ).fetchall()
    stored = 0
    for profile_id, profile_data in found:
        changed = change(profile_data)
        if changed == profile_data:
            continue
        result = connection.execute(
            sa.text(f"""UPDATE snmp_profiles SET profile_data = CAST(:data AS jsonb), updated_at = now()
                WHERE id = :id AND {BUILT_IN}"""),
            {"data": json.dumps(changed), "id": profile_id},
        )
        if result.rowcount != 1:
            # Row security lets every login read a built-in profile and hides it from writes.
            raise RuntimeError("This login cannot change the built-in SNMP profiles.")
        stored += 1
    return stored


def upgrade():
    rewrite(op.get_bind(), with_link_columns)


def downgrade():
    rewrite(op.get_bind(), without_link_columns)
