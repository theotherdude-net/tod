"""Bundled MIB names are reference data: loaded by migration, read-only, used to name traps."""

import json
from pathlib import Path

import pytest
from sqlalchemy import text

from .test_telemetry_events import source  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
FILE = Path(__file__).parents[2] / "mibs/names.json"
TOPOLOGY = "1.3.6.1.2.1.17.0.2"
VENDOR = "1.3.6.1.4.1.14988.1.1.99.0.7"


async def test_bundled_names_are_loaded_and_read_only(admin_session, app_session_factory):
    db = admin_session
    rows = json.loads(FILE.read_text())
    assert await db.scalar(text("SELECT count(*) FROM mib_names")) == len(rows) > 500
    assert (
        await db.execute(
            text("SELECT name,module,kind FROM mib_names WHERE oid=:oid"), dict(oid=TOPOLOGY)
        )
    ).one() == ("topologyChange", "BRIDGE-MIB", "notification")
    for role in ("app_user", "tod_service", "poller_user"):
        assert await db.scalar(
            text("SELECT has_table_privilege(:role,'mib_names','SELECT')"), dict(role=role)
        ) == (role != "poller_user")
        assert not await db.scalar(
            text("SELECT has_table_privilege(:role,'mib_names','INSERT,UPDATE,DELETE,TRUNCATE')"),
            dict(role=role),
        )


async def test_stored_trap_takes_its_name_from_the_bundled_mibs(source):  # noqa: F811
    s = source
    await s.db.execute(
        text("UPDATE telemetry_bindings SET protocol='trap' WHERE id=:binding"), s.row
    )
    await s.db.commit()
    revision = await s.db.scalar(
        text("SELECT revision FROM telemetry_bindings WHERE id=:binding"), s.row
    )

    def trap(oid, message="Unknown trap"):
        varbinds = [["1.3.6.1.2.1.2.2.1.1.7", "integer", "7"]]
        attributes = dict(version="2c", trap_oid=oid, varbind_count=1, varbinds=varbinds)
        return s.message(
            n=1,
            source="trap",
            binding_revision=revision,
            body=dict(message=message, attributes=attributes),
        )

    named, unknown, known = trap(TOPOLOGY), trap(VENDOR), trap("1.3.6.1.6.3.1.1.5.3", "link down")
    await s.deliver(named, unknown, known)
    stored = (
        await s.db.execute(
            text("""SELECT attributes->>'trap_oid',message,attributes->'varbinds'
            FROM telemetry_events WHERE tenant_id=:tenant ORDER BY 1"""),
            s.row,
        )
    ).all()
    # The collector's own names stand. Only an unnamed trap is looked up, by exact OID.
    assert [(oid, message) for oid, message, _ in stored] == [
        (TOPOLOGY, "topologyChange"),
        (VENDOR, "Unknown trap"),
        ("1.3.6.1.6.3.1.1.5.3", "link down"),
    ]
    assert all(row[2] == [["1.3.6.1.2.1.2.2.1.1.7", "integer", "7"]] for row in stored)


async def test_syslog_text_is_never_renamed(source):  # noqa: F811
    s = source
    await s.deliver(
        s.message(n=1, body=dict(message="Unknown trap", attributes=dict(trap_oid=TOPOLOGY)))
    )
    assert (
        await s.db.scalar(
            text("SELECT message FROM telemetry_events WHERE tenant_id=:tenant"), s.row
        )
        == "Unknown trap"
    )
