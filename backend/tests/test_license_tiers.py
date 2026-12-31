"""Offline license compatibility and coverage boundaries."""

import socket
from datetime import timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.license import RELEASE_DATE as BUILD
from app.license import LicenseError, build_payload, format_key, license_status, verify_license_key

ROOT = Path(__file__).resolve().parents[2]
DAY = timedelta(days=1)


def test_release_date_matches_web_build():
    assert f"RELEASE_DATE = '{BUILD}'" in (ROOT / "frontend/src/lib/version.ts").read_text()


@pytest.mark.parametrize(
    "tier,limit",
    [
        ("commercial", 0),
        ("legacy_lifetime", 0),
        ("msp_starter", 10),
        ("msp_pro", 50),
        ("msp_unlimited", None),
    ],
)
def test_check_without_network(tier, limit, monkeypatch):
    signer = Ed25519PrivateKey.generate()
    public = signer.public_key().public_bytes_raw().hex()
    payload = build_payload(
        "Example",
        None,
        str(BUILD - DAY),
        "A",
        tier=tier,
        max_customer_orgs=limit,
        updates_until=None if tier == "legacy_lifetime" else str(BUILD),
    )
    key = format_key(payload, signer.sign(payload))

    def offline(*args, **kwargs):
        pytest.fail("unexpected network call")

    monkeypatch.setattr(socket, "socket", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    info = verify_license_key(key, public)
    assert (info.tier, info.max_customer_orgs, info.licensee) == (tier, limit, "Example")
    status = license_status(info, 9999, limit or 0, BUILD)
    assert not any(
        status[k] for k in ("over_limit", "updates_expired", "term_expired", "over_org_limit")
    )
    later = license_status(info, 9999, (limit or 999) + 1, BUILD + DAY)
    assert later["over_org_limit"] == (limit is not None)
    assert later["term_expired"] == tier.startswith("msp_")
    assert not later["updates_expired"]


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_update_boundary(offset):
    signer = Ed25519PrivateKey.generate()
    end = str(BUILD + offset * DAY)
    payload = build_payload(
        "Example",
        None,
        str(BUILD - 2 * DAY),
        "A",
        tier="commercial",
        max_customer_orgs=0,
        updates_until=end,
    )
    public = signer.public_key().public_bytes_raw().hex()
    info = verify_license_key(format_key(payload, signer.sign(payload)), public)
    assert license_status(info, 500, 0, BUILD + DAY)["updates_expired"] == (offset < 0)
    with pytest.raises(LicenseError, match="signature"):
        verify_license_key(
            format_key(payload.replace(end.encode(), b"2099-12-31"), signer.sign(payload)), public
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"tier": "unknown"},
        {"updates_until": None},
        {"updates_until": "2026-02-30"},
        {"updates_until": "2024-01-01"},
        {"max_customer_orgs": False},
        {"max_customer_orgs": None},
        {"tier": "legacy_lifetime"},
        {"max_customer_orgs": 50},
        {"tier": "msp_pro", "max_customer_orgs": 10},
    ],
)
def test_inconsistent_signed_fields(changes):
    signer = Ed25519PrivateKey.generate()
    fields = {"tier": "commercial", "updates_until": "2027-01-01", "max_customer_orgs": 0}
    payload = build_payload("Example", None, "2026-01-01", "A", **(fields | changes))
    with pytest.raises(LicenseError):
        verify_license_key(
            format_key(payload, signer.sign(payload)), signer.public_key().public_bytes_raw().hex()
        )


def test_community_and_legacy():
    assert not license_status(None, 250, 0, BUILD)["over_limit"]
    assert license_status(None, 251, 1, BUILD)["over_limit"]
    assert license_status(None, 1, 1, BUILD)["over_org_limit"]
    signer = Ed25519PrivateKey.generate()
    payload = build_payload("Example", 500, "2025-01-01", "legacy")
    info = verify_license_key(
        format_key(payload, signer.sign(payload)), signer.public_key().public_bytes_raw().hex()
    )
    assert info.tier == "legacy_lifetime" and info.updates_until is None
    assert license_status(info, 501, 0, BUILD)["over_limit"]


async def test_ownership_defaults_and_replacement(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from uuid import UUID, uuid4

    from fastapi import HTTPException

    from app.routers import settings as routes

    rows = [SimpleNamespace(id=uuid4(), name=name) for name in ("Primary", "Affiliate", "Customer")]
    session = MagicMock()
    session.execute = AsyncMock(return_value=MagicMock())
    session.execute.return_value.all.return_value = rows
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session
    monkeypatch.setattr(routes, "AdminAsyncSessionLocal", factory)
    stored = {}

    async def update(values, user_id):
        stored.update(values)

    monkeypatch.setattr(routes, "_get_system_settings", AsyncMock(return_value=stored))
    monkeypatch.setattr(routes, "_set_system_settings", update)
    user = SimpleNamespace(user_id=uuid4())

    async def own():
        return [org["name"] for org in await routes.license_organizations() if org["own"]]

    assert await own() == ["Primary"]
    await routes.set_license_organizations([rows[1].id, rows[0].id], user)
    assert await own() == ["Primary", "Affiliate"]
    with pytest.raises(HTTPException) as error:
        await routes.set_license_organizations([UUID(int=0)], user)
    assert error.value.status_code == 400
    assert await own() == ["Primary", "Affiliate"]
    await routes.set_license_organizations([], user)
    assert await own() == []
    selection = routes.OrganizationSelection(
        own=[], groups={rows[0].id: " Customer ", rows[1].id: "CUSTOMER"}
    )
    await routes.set_license_organizations(selection, user)
    assert routes._customer_count(await routes.license_organizations()) == 2
    selection.own = [rows[0].id]
    with pytest.raises(HTTPException):
        await routes.set_license_organizations(selection, user)
    await routes.set_license_organizations(routes.OrganizationSelection(own=[]), user)
    assert routes._customer_count(await routes.license_organizations()) == 3


@pytest.mark.parametrize(
    "count,tier,cap,price",
    [
        (1, "msp_starter", 10, 499),
        (10, "msp_starter", 10, 499),
        (11, "msp_starter", 11, 549),
        (29, "msp_starter", 29, 1449),
        (30, "msp_pro", 50, 1499),
        (50, "msp_pro", 50, 1499),
        (51, "msp_pro", 51, 1549),
        (79, "msp_pro", 79, 2949),
        (80, "msp_unlimited", None, 2999),
        (1000, "msp_unlimited", None, 2999),
    ],
)
def test_customer_pricing(count, tier, cap, price):
    from app.license import msp_quote

    assert msp_quote(count) == (tier, cap, price)
    signer = Ed25519PrivateKey.generate()
    payload = build_payload(
        "QA", None, str(BUILD), "A", tier=tier, max_customer_orgs=cap, updates_until=str(BUILD)
    )
    info = verify_license_key(
        format_key(payload, signer.sign(payload)), signer.public_key().public_bytes_raw().hex()
    )
    assert not license_status(info, 2000, count, BUILD)["over_org_limit"]
    if cap:
        assert license_status(info, 2000, cap + 1, BUILD)["over_org_limit"]
