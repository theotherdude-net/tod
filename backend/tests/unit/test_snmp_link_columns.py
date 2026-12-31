"""The built-in SNMP profiles gain the link health columns, and no other profile changes."""

import copy
import importlib.util
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).parents[3]


def migration(name):
    path = next((REPO / "backend/alembic/versions").glob(name))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


seed, change = migration("038_*.py"), migration("*_snmp_link_columns.py")
# The poller's walk test reads this same file, so both sides agree on the columns.
AFTER = json.loads((REPO / "poller/internal/snmp/testdata/builtin-interfaces.json").read_text())
ADDED = {
    "ifTable": ["ifInUcastPkts", "ifInDiscards", "ifInErrors", "ifOutUcastPkts", "ifOutDiscards",
                "ifOutErrors"],
    "ifXTable": ["ifHCInUcastPkts", "ifHCOutUcastPkts"],
}  # fmt: skip


def shipped():
    return [copy.deepcopy(p["profile_data"]) for p in seed.SEED_PROFILES]


def test_every_built_in_profile_gains_the_columns_and_nothing_else_changes():
    assert len(seed.SEED_PROFILES) == 6
    for before in shipped():
        original = copy.deepcopy(before)
        after = change.with_link_columns(before)
        assert before == original  # the argument is left alone
        assert after["poll_groups"]["interfaces"] == AFTER
        for name, group in before["poll_groups"].items():
            if name != "interfaces":
                assert after["poll_groups"][name] == group
        for old, new in zip(before["poll_groups"]["interfaces"]["tables"], AFTER["tables"]):
            # What was there stays in place, in order, and the new columns follow it.
            assert new["columns"][: len(old["columns"])] == old["columns"]
            added = new["columns"][len(old["columns"]) :]
            assert [c["name"] for c in added] == ADDED[old["name"]]
            # Not a counter type: the poller keeps no delta state for these.
            assert {c["type"] for c in added} == {"integer"}
            assert all(c["oid"].startswith(old["oid"] + ".1.") for c in added)
        # Applying it again changes nothing, and taking it back gives the profile as shipped.
        assert change.with_link_columns(after) == after
        assert change.without_link_columns(after) == before


def test_a_column_that_is_already_there_is_kept_as_it_is():
    profile = shipped()[0]
    columns = profile["poll_groups"]["interfaces"]["tables"][0]["columns"]
    by_oid = {"oid": "1.3.6.1.2.1.2.2.1.14", "name": "inputErrors", "type": "counter32"}
    by_name = {"oid": "1.3.6.1.4.1.99999.1", "name": "ifOutErrors", "type": "counter32"}
    columns += [by_oid, by_name]
    after = change.with_link_columns(profile)
    found = after["poll_groups"]["interfaces"]["tables"][0]["columns"]
    assert by_oid in found and by_name in found
    assert [c["name"] for c in found].count("ifOutErrors") == 1
    assert [c["oid"] for c in found].count("1.3.6.1.2.1.2.2.1.14") == 1
    assert {"ifInDiscards", "ifOutDiscards", "ifInUcastPkts"} <= {c["name"] for c in found}
    # Taking the change back removes only what it added.
    back = change.without_link_columns(after)["poll_groups"]["interfaces"]["tables"][0]["columns"]
    assert back == columns


@pytest.mark.parametrize(
    "profile",
    [
        {},
        {"version": 1},
        {"poll_groups": None},
        {"poll_groups": {"system": seed._SYSTEM_GROUP}},
        {"poll_groups": {"interfaces": None}},
        {"poll_groups": {"interfaces": {"tables": "ifTable"}}},
        {"poll_groups": {"interfaces": {"tables": [None, {"oid": "1.3.6.1.2.1.2.2"}]}}},
        {"poll_groups": {"interfaces": {"tables": [
            {"oid": "1.3.6.1.2.1.2.2", "name": "ifTable", "columns": None},
            # Another table under the same name, and the same table under another name.
            {"oid": "1.3.6.1.4.1.99999.2", "name": "ifTable", "columns": []},
            {"oid": "1.3.6.1.2.1.2.2", "name": "ports", "columns": []},
        ]}}},
        # Made from selected interfaces: no interface group at all.
        {"selected_interfaces": {"port1": 1}, "poll_groups": {"system": seed._SYSTEM_GROUP}},
        [],
        None,
    ],
)  # fmt: skip
def test_a_profile_of_another_shape_is_left_as_it_is(profile):
    assert change.with_link_columns(profile) == profile
    assert change.without_link_columns(profile) == profile


class Connection:
    """Rows of snmp_profiles as (id, profile_data), and the statements run against them."""

    def __init__(self, rows, writable=True):
        self.rows, self.writable, self.statements = dict(rows), writable, []

    def execute(self, statement, parameters=None):
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        result = MagicMock()
        if sql.startswith("SELECT"):
            result.fetchall.return_value = list(self.rows.items())
        else:
            result.rowcount = int(self.writable and parameters["id"] in self.rows)
            if result.rowcount:
                self.rows[parameters["id"]] = json.loads(parameters["data"])
        return result


def test_only_built_in_profiles_are_read_and_only_changed_ones_are_stored():
    done = change.with_link_columns(shipped()[1])
    connection = Connection({"generic": shipped()[0], "done": done, "odd": {"poll_groups": {}}})
    assert change.rewrite(connection, change.with_link_columns) == 1
    assert connection.rows["generic"]["poll_groups"]["interfaces"] == AFTER
    assert connection.rows["done"] == done and connection.rows["odd"] == {"poll_groups": {}}
    # Every statement is limited to the profiles shipped with the product.
    assert len(connection.statements) == 2
    assert all("tenant_id IS NULL AND is_system" in sql for sql in connection.statements)
    assert change.rewrite(connection, change.with_link_columns) == 0
    assert change.rewrite(connection, change.without_link_columns) == 2
    assert connection.rows["generic"] == shipped()[0]


def test_a_login_that_cannot_write_built_in_profiles_stops_the_migration():
    connection = Connection({"generic": shipped()[0]}, writable=False)
    with pytest.raises(RuntimeError, match="built-in SNMP profiles"):
        change.rewrite(connection, change.with_link_columns)
