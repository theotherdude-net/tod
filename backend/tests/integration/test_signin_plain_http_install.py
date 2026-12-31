"""Password sign-in on an install that declares a plain-HTTP origin.

A browser on plain HTTP cannot run the one-time account security setup, so on
such an install an account that never completed it works on its password alone.
These tests pin that behaviour as it was before setup became mandatory on
HTTPS-only installs. They must keep passing unchanged.
"""

import pytest
import pytest_asyncio

from tests.integration import setup_support as support

pytestmark = pytest.mark.integration

ORDINARY_CLAIMS = {"sub", "tenant_id", "role", "type", "iat", "exp"}


@pytest_asyncio.fixture
async def site(service_engine, app_engine, monkeypatch):
    async with support.site(service_engine, app_engine, monkeypatch) as install:
        install.serve(support.WITH_PLAIN_HTTP)
        yield install


async def _assert_password_session(browser, login, account, tenant_id) -> None:
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["token_type"] == "bearer"
    assert body["auth_upgrade_required"] is True
    assert not body.get("refresh_token")
    assert set(support.claims(body["access_token"])) == ORDINARY_CLAIMS
    access_cookie = support.set_cookie(login, support.ACCESS_COOKIE)
    assert access_cookie and "HttpOnly" in access_cookie and "Secure" not in access_cookie
    assert support.set_cookie(login, support.REFRESH_COOKIE) is None

    me = await browser.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["email"] == account.email
    assert me.json()["role"] == account.role
    assert me.json()["tenant_id"] == str(tenant_id)
    assert me.json()["auth_version"] == 1

    devices = await browser.get(f"/api/tenants/{tenant_id}/devices")
    assert devices.status_code == 200, devices.text

    refresh = await browser.post("/api/auth/refresh")
    assert refresh.status_code == 401
    assert refresh.json()["detail"] == "No refresh token provided"


async def test_account_that_never_completed_setup_uses_the_product_on_its_password(
    site, admin_session
):
    tenant_id = await support.add_tenant(admin_session, "plain-http")
    admin = await support.add_account(admin_session, tenant_id, "tenant_admin")

    browser = await site.browser("http")
    login = await support.password_sign_in(browser, admin.email)
    await _assert_password_session(browser, login, admin, tenant_id)

    key = await browser.post(
        f"/api/tenants/{tenant_id}/api-keys",
        json={"name": "synthetic key", "scopes": ["devices:read"]},
    )
    assert key.status_code == 201, key.text

    # Signing in again gives the same kind of session, as often as asked.
    again = await site.browser("http")
    await _assert_password_session(
        again, await support.password_sign_in(again, admin.email), admin, tenant_id
    )


async def test_script_signing_in_with_a_bearer_token_uses_the_product(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "plain-http-script")
    operator = await support.add_account(admin_session, tenant_id, "operator")

    script = await site.browser("http")
    login = await script.post(
        "/api/auth/login", json={"email": operator.email, "password": support.PASSWORD}
    )
    assert login.status_code == 200, login.text
    assert not login.json().get("refresh_token")
    script.cookies.clear()
    devices = await script.get(
        f"/api/tenants/{tenant_id}/devices", headers=support.bearer(login.json()["access_token"])
    )
    assert devices.status_code == 200, devices.text


async def test_user_created_by_an_administrator_signs_in_on_its_password(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "plain-http-created")
    admin = await support.add_account(admin_session, tenant_id, "tenant_admin")

    admin_browser = await site.browser("http")
    assert (await support.password_sign_in(admin_browser, admin.email)).status_code == 200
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

    class Viewer:
        email = "created-viewer@example.com"
        role = "viewer"

    browser = await site.browser("http")
    login = await support.password_sign_in(browser, Viewer.email)
    await _assert_password_session(browser, login, Viewer, tenant_id)


async def test_account_after_a_password_reset_signs_in_on_its_new_password(site, admin_session):
    tenant_id = await support.add_tenant(admin_session, "plain-http-reset")
    operator = await support.add_account(admin_session, tenant_id, "operator")
    token = await support.add_reset_link(admin_session, operator.id)

    visitor = await site.browser("http")
    reset = await visitor.post(
        "/api/auth/reset-password", json={"token": token, "new_password": support.NEW_PASSWORD}
    )
    assert reset.status_code == 200, reset.text

    old = await support.password_sign_in(await site.browser("http"), operator.email)
    assert old.status_code == 401

    browser = await site.browser("http")
    login = await support.password_sign_in(browser, operator.email, support.NEW_PASSWORD)
    await _assert_password_session(browser, login, operator, tenant_id)
