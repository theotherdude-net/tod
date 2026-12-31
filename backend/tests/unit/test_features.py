"""Compare the read-only candidate with the current inventory contract."""

import json
from pathlib import Path

import pytest

from app.integrations.features import Feature, declared, effective, validate
from app.integrations.sdk import capabilities

CASES = json.loads((Path(__file__).parents[1] / "fixtures/providers.json").read_text())


@pytest.mark.parametrize("row", CASES, ids=lambda row: row["provider"])
def test_current_provider_contract(row):
    assert capabilities(row["provider"]) == tuple(row["capabilities"])


@pytest.mark.parametrize("row", CASES, ids=lambda row: row["provider"])
def test_read_only_provider_table(row):
    provider = row["provider"]
    assert declared(provider) == capabilities(provider)
    context = dict(authorized=True, scope="organization", enabled=True, evidence="supported")
    for name in {name for case in CASES for name in case["capabilities"]}:
        expected = "supported" if name in row["capabilities"] else "unsupported"
        if provider == "unknown" and name not in row["capabilities"]:
            expected = "unknown"
        assert effective(provider, name, **context) == expected


@pytest.mark.parametrize(
    "override,expected",
    [
        ({"enabled": False}, "disabled"),
        ({"evidence": "unavailable"}, "unavailable"),
        ({"evidence": "unsupported"}, "unsupported"),
        ({"evidence": "unknown"}, "unknown"),
        ({"authorized": False, "enabled": False}, "denied"),
        ({"scope": "all"}, "select_organization"),
        ({"scope": "invalid"}, "denied"),
    ],
)
def test_effective_decision(override, expected):
    context = dict(authorized=True, scope="organization", enabled=True, evidence="supported")
    assert effective("routeros", "terminal", **(context | override)) == expected


def test_authorized_aggregate_inventory_and_revocation():
    for case in CASES:
        for scope in ("all", "organization"):
            args = dict(scope=scope, enabled=True, evidence="supported")
            for authorized, expected in [(True, "supported"), (False, "denied")]:
                assert (
                    effective(case["provider"], "inventory", authorized=authorized, **args)
                    == expected
                )


def test_declaration_dependencies():
    base = Feature("inventory")
    child = Feature("monitor", requires=("inventory",), actions=("show",))
    table = validate((child, base))
    assert list(table.items()) == list(validate((base, child)).items())
    with pytest.raises(TypeError):
        table["monitor"] = base
    for definitions, reason in [
        ((base, base), "duplicate feature"),
        ((child,), "missing provider"),
        ((child, Feature("inventory", requires=("monitor",))), "cycle"),
        ((Feature("a", requires=("a",)),), "cycle"),
        ((Feature("a", minimum=2),), "incompatible"),
        ((Feature("a", maximum=0),), "incompatible"),
        ((Feature("a", version=0),), "version"),
        ((base, child, Feature("a", actions=("show",))), "duplicate action"),
        ((Feature("a", actions=("show", "show")),), "duplicate action"),
    ]:
        with pytest.raises(ValueError, match=reason):
            validate(definitions)
