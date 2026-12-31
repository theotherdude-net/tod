"""Names for trap and variable OIDs, loaded from the bundled MIB files."""

import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "069"
down_revision = "068"
branch_labels = None
depends_on = None

# Written by `tod-mib-parser --names backend/mibs`. A poller test fails when it is stale.
NAMES = Path(__file__).parents[2] / "mibs" / "names.json"


def upgrade():
    # Public reference data with no tenant: every role that reads events may read
    # it and only a migration writes it.
    op.execute("""CREATE TABLE mib_names (
        oid varchar(512) PRIMARY KEY CHECK (oid ~ '^[0-9]+([.][0-9]+)*$'),
        name varchar(128) NOT NULL CHECK (name <> ''),
        module varchar(128) NOT NULL,
        kind text NOT NULL CHECK (kind IN ('notification','object')))""")
    op.execute("REVOKE ALL ON mib_names FROM PUBLIC,app_user,poller_user,tod_service")
    op.execute("GRANT SELECT ON mib_names TO app_user,tod_service")
    rows = [
        dict(zip(("oid", "name", "module", "kind"), row)) for row in json.loads(NAMES.read_text())
    ]
    op.get_bind().execute(
        sa.text("""INSERT INTO mib_names(oid,name,module,kind)
            SELECT oid,name,module,kind FROM jsonb_to_recordset(CAST(:rows AS jsonb))
              r(oid text,name text,module text,kind text)"""),
        dict(rows=json.dumps(rows)),
    )


def downgrade():
    op.execute("DROP TABLE mib_names")
