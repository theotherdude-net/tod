"""The one-time account security setup on an install whose origins are all HTTPS.

An account that has not completed setup signs in with its password and gets a
session that reaches the setup routes, its own identity and sign-out, and nothing
else. The session becomes an ordinary one only by completing setup and signing in
with the new credentials. These tests use the real route table, PostgreSQL and
Redis.
"""

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.config import settings
from app.services.auth import create_refresh_token
from tests import setup_walk
from tests.integration import setup_support as support

pytestmark = pytest.mark.integration

ORDINARY_CLAIMS = {"sub", "tenant_id", "role", "type", "iat", "exp"}
KEY = {"name": "synthetic key", "scopes": ["devices:read"]}


@pytest_asyncio.fixture
async def site(service_engine, app_engine, monkeypatch):
    async with support.site(service_engine, app_engine, monkeypatch) as install:
        install.serve(support.HTTPS_ONLY)
        yield install


def _assert_refused(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == setup_walk.REFUSAL


async def _setup_session(site, email: str, password: str = support.PASSWORD):
    """Sign in by password and assert the session is a setup session."""
    browser = await site.browser()
    login = await support.password_sign_in(browser, email, password)
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["auth_upgrade_required"] is True
    assert not body.get("refresh_token")
    assert support.set_cookie(login, support.REFRESH_COOKIE) is None
    cookie = support.set_cookie(login, support.ACCESS_COOKIE)
    assert cookie and "HttpOnly" in cookie and "Secure" in cookie
    claims = support.claims(body["access_token"])
    assert set(claims) == ORDINARY_CLAIMS | {"setup"} and claims["setup"] is True
    return browser, body["access_token"]


async def _complete_setup(site, browser, email: str, password: str = support.PASSWORD):
    """Finish setup, then sign in as the browser does and return the ordinary session."""
    registered, identity = await support.register_setup(browser, email, password)
    assert registered.status_code == 200, registered.text
    signed_in = await site.browser()
    verified = await support.srp_sign_in(signed_in, email, identity)
    assert verified.status_code == 200, verified.text
    assert set(support.claims(verified.json()["access_token"])) == ORDINARY_CLAIMS
    return signed_in


async def test_account_reaches_setup_completes_it_and_then_uses_the_product(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "https-setup")
    admin = await support.add_account(admin_session, tenant_id, "tenant_admin")
    devices = f"/api/tenants/{tenant_id}/devices"
    browser, _ = await _setup_session(site, admin.email)

    me = await browser.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["email"] == admin.email
    assert me.json()["setup_required"] is True
    kit = await browser.get("/api/auth/emergency-kit-template")
    assert kit.status_code == 200
    assert kit.headers["content-type"] == "application/pdf"
    _assert_refused(await browser.get(devices))
    _assert_refused(await browser.get("/api/tenants"))
    _assert_refused(await browser.post("/api/auth/sse-token"))

    signed_in = await _complete_setup(site, browser, admin.email)

    # The session that did the setup stays a setup session until it expires.
    _assert_refused(await browser.get(devices))
    listed = await signed_in.get(devices)
    assert listed.status_code == 200, listed.text
    me = await signed_in.get("/api/auth/me")
    assert me.json()["setup_required"] is False
    assert me.json()["auth_version"] == 2
    key = await signed_in.post(f"/api/tenants/{tenant_id}/api-keys", json=KEY)
    assert key.status_code == 201, key.text
    by_password = await support.password_sign_in(await site.browser(), admin.email)
    assert by_password.status_code == 401


async def test_setup_session_is_refused_on_every_registered_route_but_the_setup_routes(
    site, admin_session
):
    tenant_id = await support.add_tenant(admin_session, "https-walk")
    admin = await support.add_account(admin_session, tenant_id, "tenant_admin")
    browser, token = await _setup_session(site, admin.email)
    browser.cookies.clear()

    routes = setup_walk.registered(site.app)
    assert {(method, path) for method, path, _ in routes} >= setup_walk.SETUP_ROUTES
    assert sum(reads for _, _, reads in routes) > 300
    problems = await setup_walk.reach(site.app, browser, token)
    assert not problems, "\n".join(problems)


async def test_first_administrator_gets_a_setup_session(site, admin_session, monkeypatch):
    from app.main import bootstrap_first_admin

    monkeypatch.setattr(settings, "FIRST_ADMIN_EMAIL", "first-admin@example.com")
    monkeypatch.setattr(settings, "FIRST_ADMIN_PASSWORD", support.PASSWORD)
    await bootstrap_first_admin()

    browser, _ = await _setup_session(site, "first-admin@example.com")
    _assert_refused(await browser.get("/api/tenants"))
    _assert_refused(await browser.get("/api/system-health/checks"))
    signed_in = await _complete_setup(site, browser, "first-admin@example.com")
    tenants = await signed_in.get("/api/tenants")
    assert tenants.status_code == 200, tenants.text


async def test_user_created_by_an_administrator_gets_a_setup_session(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "https-created")
    admin = await support.add_account(admin_session, tenant_id, "tenant_admin")
    browser, _ = await _setup_session(site, admin.email)
    admin_browser = await _complete_setup(site, browser, admin.email)
    created = await admin_browser.post(
        f"/api/tenants/{tenant_id}/users",
        json={
            "name": "Synthetic viewer",
            "email": "created-viewer@example.com",
            "password": support.PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 201, created.text

    viewer, _ = await _setup_session(site, "created-viewer@example.com")
    _assert_refused(await viewer.get(f"/api/tenants/{tenant_id}/devices"))
    signed_in = await _complete_setup(site, viewer, "created-viewer@example.com")
    listed = await signed_in.get(f"/api/tenants/{tenant_id}/devices")
    assert listed.status_code == 200, listed.text


async def test_account_after_a_password_reset_gets_a_setup_session(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "https-reset")
    operator = await support.add_account(admin_session, tenant_id, "operator")
    devices = f"/api/tenants/{tenant_id}/devices"
    browser, _ = await _setup_session(site, operator.email)
    before_reset = await _complete_setup(site, browser, operator.email)
    assert (await before_reset.get(devices)).status_code == 200

    token = await support.add_reset_link(admin_session, operator.id)
    reset = await (await site.browser()).post(
        "/api/auth/reset-password", json={"token": token, "new_password": support.NEW_PASSWORD}
    )
    assert reset.status_code == 200, reset.text
    # The reset ends the sessions that existed before it.
    assert (await before_reset.get(devices)).status_code == 401

    again, _ = await _setup_session(site, operator.email, support.NEW_PASSWORD)
    _assert_refused(await again.get(devices))
    signed_in = await _complete_setup(site, again, operator.email, support.NEW_PASSWORD)
    assert (await signed_in.get(devices)).status_code == 200


async def test_setup_session_cannot_create_an_api_key(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "https-key")
    admin = await support.add_account(admin_session, tenant_id, "tenant_admin")
    browser, token = await _setup_session(site, admin.email)

    _assert_refused(await browser.post(f"/api/tenants/{tenant_id}/api-keys", json=KEY))
    script = await site.browser()
    _assert_refused(
        await script.post(
            f"/api/tenants/{tenant_id}/api-keys", json=KEY, headers=support.bearer(token)
        )
    )
    _assert_refused(await browser.get(f"/api/tenants/{tenant_id}/api-keys"))
    assert await admin_session.scalar(text("SELECT count(*) FROM api_keys")) == 0


async def test_signing_in_again_or_refreshing_does_not_shed_the_marker(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "https-again")
    operator = await support.add_account(admin_session, tenant_id, "operator")
    devices = f"/api/tenants/{tenant_id}/devices"

    for _ in range(2):
        browser, _ = await _setup_session(site, operator.email)
        _assert_refused(await browser.get(devices))
        refresh = await browser.post("/api/auth/refresh")
        assert refresh.status_code == 401
        assert refresh.json()["detail"] == "No refresh token provided"

    # No refresh token is issued to such an account. One that exists all the same
    # must not turn into an ordinary session.
    script = await site.browser()
    refresh = await script.post(
        "/api/auth/refresh", json={"refresh_token": create_refresh_token(operator.id)}
    )
    assert refresh.status_code == 200, refresh.text
    assert support.claims(refresh.json()["access_token"])["setup"] is True
    _assert_refused(await script.get(devices))
    script.cookies.clear()
    _assert_refused(
        await script.get(devices, headers=support.bearer(refresh.json()["access_token"]))
    )


async def test_script_signing_in_with_a_bearer_token_is_refused(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "https-script")
    operator = await support.add_account(admin_session, tenant_id, "operator")
    script = await site.browser()
    login = await script.post(
        "/api/auth/login", json={"email": operator.email, "password": support.PASSWORD}
    )
    assert login.status_code == 200, login.text
    script.cookies.clear()
    _assert_refused(
        await script.get(
            f"/api/tenants/{tenant_id}/devices",
            headers=support.bearer(login.json()["access_token"]),
        )
    )


async def test_another_organization_is_unaffected(site, admin_session):
    pending_org = await support.add_tenant(admin_session, "https-pending")
    other_org = await support.add_tenant(admin_session, "https-other")
    pending = await support.add_account(admin_session, pending_org, "tenant_admin")
    other = await support.add_account(admin_session, other_org, "tenant_admin")

    other_setup, _ = await _setup_session(site, other.email)
    other_browser = await _complete_setup(site, other_setup, other.email)
    pending_browser, _ = await _setup_session(site, pending.email)

    listed = await other_browser.get(f"/api/tenants/{other_org}/devices")
    assert listed.status_code == 200, listed.text
    key = await other_browser.post(f"/api/tenants/{other_org}/api-keys", json=KEY)
    assert key.status_code == 201, key.text
    crossed = await other_browser.get(f"/api/tenants/{pending_org}/devices")
    assert crossed.status_code == 403
    assert crossed.json()["detail"] != setup_walk.REFUSAL
    _assert_refused(await pending_browser.get(f"/api/tenants/{other_org}/devices"))
    _assert_refused(await pending_browser.get(f"/api/tenants/{pending_org}/devices"))


async def test_account_with_no_verifier_and_no_flag_gets_a_setup_session(site, admin_session):
    """A row from an older version may lack the flag. What counts is that setup was never done."""
    tenant_id = await support.add_tenant(admin_session, "https-unflagged")
    operator = await support.add_account(admin_session, tenant_id, "operator", setup_pending=False)
    devices = f"/api/tenants/{tenant_id}/devices"

    browser, _ = await _setup_session(site, operator.email)
    _assert_refused(await browser.get(devices))
    _assert_refused(await browser.post(f"/api/tenants/{tenant_id}/api-keys", json=KEY))
    # Such an account could hold a refresh token from before the upgrade.
    script = await site.browser()
    refresh = await script.post(
        "/api/auth/refresh", json={"refresh_token": create_refresh_token(operator.id)}
    )
    assert refresh.status_code == 200, refresh.text
    assert support.claims(refresh.json()["access_token"])["setup"] is True
    _assert_refused(await script.get(devices))

    signed_in = await _complete_setup(site, browser, operator.email)
    assert (await signed_in.get(devices)).status_code == 200


async def test_leaving_setup_before_enrolling_leaves_the_password_working(site, admin_session):
    """The browser shows the Secret Key before it enrols. Leaving then changes nothing here."""
    tenant_id = await support.add_tenant(admin_session, "https-not-enrolled")
    viewer = await support.add_account(admin_session, tenant_id, "viewer")

    browser, _ = await _setup_session(site, viewer.email)
    assert (await browser.get("/api/auth/me")).status_code == 200
    assert (await browser.get("/api/auth/emergency-kit-template")).status_code == 200
    # Cancel signs out. Closing the tab does not even do that.
    assert (await browser.post("/api/auth/logout")).status_code == 204

    for _ in range(2):
        again, _ = await _setup_session(site, viewer.email)
    signed_in = await _complete_setup(site, again, viewer.email)
    assert (await signed_in.get(f"/api/tenants/{tenant_id}/devices")).status_code == 200


async def test_leaving_before_the_first_secret_key_sign_in_leaves_no_ordinary_session(
    site, admin_session
):
    """Setup is registered, then the browser is closed while the Secret Key is on screen."""
    tenant_id = await support.add_tenant(admin_session, "https-left")
    viewer = await support.add_account(admin_session, tenant_id, "viewer")
    devices = f"/api/tenants/{tenant_id}/devices"
    browser, _ = await _setup_session(site, viewer.email)
    registered, identity = await support.register_setup(browser, viewer.email)
    assert registered.status_code == 200, registered.text

    # The next visit, with the cookies the browser kept.
    me = await browser.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["setup_required"] is True
    _assert_refused(await browser.get(devices))
    assert (await browser.post("/api/auth/refresh")).status_code == 401
    by_password = await support.password_sign_in(await site.browser(), viewer.email)
    assert by_password.status_code == 401

    # Only the credentials made during setup, Secret Key included, open the product.
    signed_in = await site.browser()
    assert (await support.srp_sign_in(signed_in, viewer.email, identity)).status_code == 200
    assert (await signed_in.get(devices)).status_code == 200


async def test_sixth_password_sign_in_in_a_minute_from_one_address_is_rate_limited(
    site, admin_session
):
    tenant_id = await support.add_tenant(admin_session, "https-limited")
    operator = await support.add_account(admin_session, tenant_id, "operator")
    browser = await site.browser()
    for _ in range(5):
        assert (await support.password_sign_in(browser, operator.email)).status_code == 200
    limited = await support.password_sign_in(browser, operator.email)
    assert limited.status_code == 429
    # The web interface reads "detail" for its message. This reply has none.
    assert limited.json() == {"error": "Rate limit exceeded: 5 per 1 minute"}
