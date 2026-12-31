"""Sentences the server sends to a person use the names the screens use.

Status codes, field names, error codes, paths and audit actions are not sentences and are
not read here. Neither are log lines, SQL or documentation strings.
"""

import ast
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "app"
# Modules whose sentences reach a screen and have been brought in line.
MODULES = [
    "integrations/unifi.py",
    "routers/agents.py",
    "routers/checks.py",
    "routers/integrations.py",
    "routers/snmp_profiles.py",
    "routers/vpn_targets.py",
    "schemas/profile_name.py",
    "services/backup_service.py",
    "services/checks.py",
    "services/credential_profile_service.py",
    "services/interface_discovery.py",
    "services/upgrade_service.py",
]
# What a person could read before, and the name that replaces it.
OLD = {
    "Device credentials": r"credentials? profiles?",
    "SNMP collection templates": r"SNMP (device |collection )?profiles?",
    "Remote pollers": r"\bagents?\b",
    "Connected services": r"\bintegrations?\b",
    'never the bare word "profile"': r"\bprofiles?\b",
}
# Sentences that keep the program's word, each for a stated reason.
KEPT = {
    "remote agents": "the group's name in the API reference",
    "Invalid agent": "answered to the agent program when its key is not accepted",
    "Invalid or revoked agent": "answered to the agent program when its key is not accepted",
}
QUIET = {"debug", "info", "warning", "error", "exception", "critical", "text"}


def sentences(source: str) -> list[str]:
    """String constants of a module that are prose: not documentation, log lines or SQL."""
    tree = ast.parse(source)
    skipped = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skipped.add(id(first.value))
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in QUIET or name.startswith("Query") or name == "Field":
                skipped.update(id(part) for arg in node.args for part in ast.walk(arg))
                skipped.update(id(part) for k in node.keywords for part in ast.walk(k.value))
            if getattr(node.func, "attr", "") in {"get", "post", "put", "delete", "patch"}:
                skipped.update(id(part) for k in node.keywords for part in ast.walk(k.value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
        and re.search(r"[A-Za-z]{2,} [A-Za-z]{2,}", node.value)
        and not re.search(r"=:|CAST\(", node.value)
    ]


@pytest.mark.parametrize("module", MODULES)
def test_no_old_name_is_sent_to_a_person(module):
    found = [
        f"{name}: {sentence!r}"
        for sentence in sentences((APP / module).read_text())
        for name, pattern in OLD.items()
        if re.search(pattern, sentence, re.I) and sentence not in KEPT
    ]
    assert found == []


def test_only_prose_is_read():
    source = '''
"""A module about agents."""
import logging
from sqlalchemy import text
log = logging.getLogger(__name__)
def f(db):
    """Find an agent profile."""
    log.warning("No agent for this profile")
    db.execute(text("SELECT * FROM remote_agents a JOIN snmp_profiles p ON true WHERE profile IS NULL"))
    db.execute("name=:name,options=CAST(:options AS jsonb), agents=:agents")
    raise ValueError("Choose an SNMP profile.")
'''
    assert sentences(source) == ["Choose an SNMP profile."]
