"""Named client account policy and customer aggregation."""

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import client_it
from app.routers.users import _validate_client


def test_shared_limit_counts_accounts_across_sites_without_colliding_with_single_sites():
    a, b, c = uuid4(), uuid4(), uuid4()
    grouped = {a: " Acme ", b: "ACME"}
    assert client_it.check_counts([(a, 1), (b, 1), (c, 2)], set(), grouped) == {"acme": 2, c: 2}
    assert client_it.check_counts([(a, 2), (c, 1)], set(), {a: str(c)}) == {str(c): 2, c: 1}
    for owned, groups in [({a}, {}), (set(), grouped)]:
        with pytest.raises(HTTPException) as error:
            client_it.check_counts([(a, 2), (b, 1)], owned, groups)
        assert error.value.status_code == 409


@pytest.mark.parametrize("tier", ["msp_starter", "msp_pro", "msp_unlimited", "commercial"])
def test_term_is_inclusive(monkeypatch, tier):
    today = date(2026, 12, 22)
    info = SimpleNamespace(tier=tier, issued=str(today), updates_until=today)
    monkeypatch.setattr(client_it, "verify_license_key", lambda *_: info)
    if tier.startswith("msp_"):
        client_it.require_msp("fixture", today)
    for delta in [-1, 1] if tier.startswith("msp_") else [0]:
        with pytest.raises(HTTPException) as error:
            client_it.require_msp("fixture", today + timedelta(days=delta))
        assert error.value.status_code == 409


def test_invalid_license():
    with pytest.raises(HTTPException) as error:
        client_it.require_msp("", date(2026, 12, 22))
    assert error.value.status_code == 409


@pytest.mark.parametrize(
    "role,name", [("tenant_admin", "Pat"), ("super_admin", "Pat"), ("operator", "  ")]
)
async def test_requires_named_non_admin(role, name):
    with pytest.raises(HTTPException) as error:
        await _validate_client(None, SimpleNamespace(role=role, name=name, client_it=True), False)
    assert error.value.status_code == 422
