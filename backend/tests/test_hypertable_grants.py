"""A migration grants on a hypertable to people only through the helper that closes its chunks."""

import re
from pathlib import Path

import pytest

from app import hypertable_grants

# The migration that turned every such grant into column grants. Later ones follow the rule.
RULE_FROM = 83
HYPERTABLES = (
    "check_results",
    "flow_minutes",
    "health_metrics",
    "interface_health",
    "interface_metrics",
    "rf_monitor_stats",
    "snmp_metrics",
    "telemetry_events",
    "wireless_metrics",
    "wireless_registrations",
)
# One line that grants to a role row security applies to.
DIRECT = re.compile(r"""GRANT\b[^\n"']*\bTO\b[^\n"']*\b(app_user|PUBLIC)\b""", re.IGNORECASE)
TOUCHES = re.compile(r"create_hypertable|\b(" + "|".join(HYPERTABLES) + r")\b")


def direct_grants(source):
    """Lines of a migration that grant to people directly, when it names a hypertable."""
    if not TOUCHES.search(source):
        return []
    return [line.strip() for line in source.splitlines() if DIRECT.search(line)]


def test_the_rule_sees_a_direct_grant_and_not_the_helper_or_another_role():
    assert direct_grants('op.execute("GRANT SELECT ON flow_minutes TO app_user")')
    assert direct_grants('op.execute(f"GRANT {people} ON {table} TO app_user")\n# check_results')
    assert direct_grants(
        "create_hypertable('new_samples','time')\nGRANT SELECT ON new_samples TO PUBLIC"
    )
    assert not direct_grants('op.execute("GRANT SELECT ON devices TO app_user")')
    assert not direct_grants('op.execute("GRANT SELECT ON flow_minutes TO tod_service")')
    assert not direct_grants('hypertable_grants.grant("SELECT", "flow_minutes")')
    assert not direct_grants('op.execute("REVOKE ALL ON flow_minutes FROM PUBLIC,app_user")')


def test_no_later_migration_grants_on_a_hypertable_to_people_directly():
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    seen, found = set(), {}
    for path in sorted(versions.glob("[0-9][0-9][0-9]_*.py")):
        seen.add(int(path.name[:3]))
        if int(path.name[:3]) > RULE_FROM:
            lines = direct_grants(path.read_text())
            if lines:
                found[path.name] = lines
    assert RULE_FROM in seen
    assert found == {}, "Use app.hypertable_grants.grant, which also closes the existing chunks"


def test_the_helper_grants_by_column_and_then_closes_the_chunks():
    sql = hypertable_grants.statement(
        "select, insert", "flow_minutes", columns=("bytes", "packets")
    )
    assert "ARRAY['SELECT', 'INSERT']" in sql
    assert "attname IN ('bytes', 'packets')" in sql
    assert sql.index("GRANT %s ON public.flow_minutes TO app_user") < sql.index(
        "REVOKE ALL ON %s FROM app_user"
    )
    assert "attname IN" not in hypertable_grants.statement("SELECT", "flow_minutes", "PUBLIC")


@pytest.mark.parametrize(
    "arguments",
    [
        ("DELETE", "flow_minutes"),
        ("SELECT, TRUNCATE", "flow_minutes"),
        ("SELECT", "flow_minutes; DROP TABLE users"),
        ("SELECT", "flow_minutes", "app_user, PUBLIC"),
        ("SELECT", "flow_minutes", "app_user", ("bytes) ON users TO PUBLIC --",)),
    ],
)
def test_the_helper_refuses_what_cannot_be_granted_by_column_and_names_it_did_not_expect(arguments):
    with pytest.raises(ValueError):
        hypertable_grants.statement(*arguments)
