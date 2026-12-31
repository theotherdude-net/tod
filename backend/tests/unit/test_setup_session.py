"""A session of an account that has not completed setup, with stand-ins for storage.

On an install whose origins are all HTTPS such a session carries a marker and
reaches the setup routes only. The same rules run against a real database and
the real route table in tests/integration/test_setup_session.py.
"""

import socket
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import jwt
import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.database import get_admin_db, get_db
from app import main
from app.main import app
from app.routers import auth
from app.services import auth as tokens
from tests import setup_walk

HTTPS_ONLY = "https://tod.example.test"
WITH_PLAIN_HTTP = "https://tod.example.test,http://tod.example.test"
SIGN_IN = {"email": "synthetic@example.com", "password": "fake-password-not-a-secret"}
ORDINARY_CLAIMS = {"sub", "tenant_id", "role", "type", "iat", "exp"}


def _claims(token: str) -> dict:
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])


@pytest.fixture
def account():
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        email=SIGN_IN["email"],
        name="Synthetic account",
        role="super_admin",
        is_active=True,
        srp_verifier=None,
        hashed_password="fake-hash",
        auth_version=1,
        must_upgrade_auth=True,
    )


@pytest.fixture
async def browser(monkeypatch, account):
    """The real application with the database and Redis replaced by stand-ins."""
    found = Mock()
    found.scalar_one_or_none.return_value = account
    db = AsyncMock()
    db.execute.return_value = found
    redis = AsyncMock()
    redis.get.return_value = None

    # Nothing here needs a socket. A walk that fails open must not reach one either.
    monkeypatch.setattr(socket.socket, "connect", Mock(side_effect=OSError("no network")))
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    monkeypatch.setitem(app.dependency_overrides, get_admin_db, lambda: db)
    monkeypatch.setattr(settings, "CORS_ORIGINS", HTTPS_ONLY)
    monkeypatch.setattr(tokens, "_redis", redis)
    monkeypatch.setattr(auth.limiter, "enabled", False)
    monkeypatch.setattr(auth, "verify_password", lambda *args: True)
    monkeypatch.setattr(auth, "AdminAsyncSessionLocal", MagicMock())
    monkeypatch.setattr(auth, "log_action", AsyncMock())
    # The readiness probe waits on services this test does not start.
    monkeypatch.setattr(main, "check_health_ready", AsyncMock(return_value={"status": "healthy"}))
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url=HTTPS_ONLY) as client:
        yield client


def test_marker_is_one_extra_claim_and_an_ordinary_token_is_unchanged():
    user, tenant = uuid.uuid4(), uuid.uuid4()
    ordinary = _claims(tokens.create_access_token(user, tenant, "viewer"))
    marked = _claims(tokens.create_access_token(user, tenant, "viewer", setup=True))
    assert set(ordinary) == ORDINARY_CLAIMS
    assert set(marked) == ORDINARY_CLAIMS | {"setup"}
    assert marked["setup"] is True


def test_marked_token_is_refused_unless_the_reader_asks_for_it():
    marked = tokens.create_access_token(uuid.uuid4(), uuid.uuid4(), "viewer", setup=True)
    with pytest.raises(HTTPException) as refused:
        tokens.verify_token(marked, expected_type="access")
    assert refused.value.status_code == 401
    assert tokens.verify_token(marked, expected_type="access", allow_setup=True)["setup"] is True


def test_only_the_session_dependency_reads_a_marked_token():
    sources = Path(tokens.__file__).resolve().parents[1]
    readers = sorted(
        str(path.relative_to(sources))
        for path in sources.rglob("*.py")
        if "allow_setup=True" in path.read_text()
    )
    assert readers == ["middleware/tenant_context.py"]


@pytest.mark.parametrize(
    "origins,flagged,marked,sent_to_setup",
    [
        (HTTPS_ONLY, True, True, True),
        # Completing setup is what matters, not the flag: an old row may lack it.
        (HTTPS_ONLY, False, True, True),
        (WITH_PLAIN_HTTP, True, False, True),
        (WITH_PLAIN_HTTP, False, False, False),
    ],
)
async def test_password_sign_in_gives_a_setup_session_on_an_https_install_only(
    browser, account, monkeypatch, origins, flagged, marked, sent_to_setup
):
    monkeypatch.setattr(settings, "CORS_ORIGINS", origins)
    account.must_upgrade_auth = flagged
    for _ in range(2):
        login = await browser.post("/api/auth/login", json=SIGN_IN)
        assert login.status_code == 200, login.text
        assert login.json()["auth_upgrade_required"] is sent_to_setup
        assert bool(login.json().get("refresh_token")) is not sent_to_setup
        expected = ORDINARY_CLAIMS | {"setup"} if marked else ORDINARY_CLAIMS
        assert set(_claims(login.json()["access_token"])) == expected


@pytest.mark.parametrize(
    "origins,flagged,verifier,marked",
    [
        (HTTPS_ONLY, True, None, True),
        (HTTPS_ONLY, False, None, True),
        (HTTPS_ONLY, False, b"\x01", False),
        (WITH_PLAIN_HTTP, True, None, False),
    ],
)
async def test_refresh_does_not_shed_the_marker(
    browser, account, monkeypatch, origins, flagged, verifier, marked
):
    monkeypatch.setattr(settings, "CORS_ORIGINS", origins)
    account.must_upgrade_auth = flagged
    account.srp_verifier = verifier
    refresh = await browser.post(
        "/api/auth/refresh", json={"refresh_token": tokens.create_refresh_token(account.id)}
    )
    assert refresh.status_code == 200, refresh.text
    assert ("setup" in _claims(refresh.json()["access_token"])) is marked
    # The answer says what the session is, as the sign-in answer does.
    assert refresh.json()["auth_upgrade_required"] is marked


async def test_setup_session_is_refused_on_every_route_but_the_setup_routes(browser):
    login = await browser.post("/api/auth/login", json=SIGN_IN)
    assert login.status_code == 200, login.text
    browser.cookies.clear()
    routes = setup_walk.registered(app)
    assert {(m, p) for m, p, _ in routes} >= setup_walk.SETUP_ROUTES
    assert sum(reads for _, _, reads in routes) > 300
    problems = await setup_walk.reach(app, browser, login.json()["access_token"])
    assert not problems, "\n".join(problems)


async def test_identity_says_whether_the_session_is_a_setup_session(browser, account):
    marked = tokens.create_access_token(account.id, None, account.role, setup=True)
    ordinary = tokens.create_access_token(account.id, None, account.role)
    for token, expected in ((marked, True), (ordinary, False)):
        me = await browser.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200, me.text
        assert me.json()["setup_required"] is expected


@pytest.mark.parametrize("origins,said", [(HTTPS_ONLY, False), (WITH_PLAIN_HTTP, True)])
async def test_system_health_says_when_setup_is_not_enforced(
    monkeypatch, tmp_path, origins, said, isolated_health_checks
):
    from app.services import system_checks

    monkeypatch.setattr(settings, "CORS_ORIGINS", origins)
    monkeypatch.setattr(settings, "GIT_STORE_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "PROMETHEUS_URL", "")
    up = AsyncMock(return_value={"status": "up"})
    for probe in ("_check_postgres", "_check_nats", "_check_redis", "_http_probe"):
        monkeypatch.setattr(system_checks, probe, up)
    monkeypatch.setattr(system_checks, "database_summary", AsyncMock(side_effect=ValueError))

    report = await system_checks.report()

    notices = [
        "Account security setup is unavailable without HTTPS, and this install has a "
        "configured address that is not HTTPS (http://tod.example.test). Accounts that "
        "have not completed setup are protected by password only."
    ]
    assert report["notices"] == (notices if said else [])
    # The notice is information for the operator. It is not a failing check.
    assert "Account security setup" not in {check["name"] for check in report["checks"]}


@pytest.mark.parametrize(
    "environment,origins,warned",
    [
        ("production", "https://tod.example.test, HTTP://tod.example.test:8080", True),
        ("production", HTTPS_ONLY, False),
        ("production", "", False),
        ("staging", WITH_PLAIN_HTTP, False),
        ("dev", WITH_PLAIN_HTTP, False),
    ],
)
def test_production_start_up_warns_about_a_plain_http_origin(
    monkeypatch, capsys, environment, origins, warned
):
    from app import config

    monkeypatch.setattr(settings, "ENVIRONMENT", environment)
    monkeypatch.setattr(settings, "CORS_ORIGINS", origins)
    config.warn_plain_http_origins(settings)
    line = (
        "WARNING: CORS_ORIGINS has an origin that is not HTTPS (HTTP://tod.example.test:8080). "
        "Account security setup is not enforced and cookies are not marked Secure. "
        "Use only https:// origins to turn both on.\n"
    )
    assert capsys.readouterr().err == (line if warned else "")


def test_settings_are_checked_for_plain_http_origins_when_they_are_loaded(monkeypatch):
    from app import config

    warn = Mock()
    monkeypatch.setattr(config, "warn_plain_http_origins", warn)
    loaded = config.get_settings.__wrapped__()
    warn.assert_called_once_with(loaded)
