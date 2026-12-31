"""Real browser-shaped requests through TOD, PostgreSQL, SRP and Redis."""

import asyncio
import json
import secrets
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.services import auth
from tests.integration import setup_support as support
from tests.integration.mfa_support import (
    AUTH,
    account,
    browser,
    enroll,
    finish,
    manage,
    pending,
    proof,
    simulated_authenticator,
    srp,
)

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def site(service_engine, app_engine, monkeypatch):
    async with support.site(service_engine, app_engine, monkeypatch) as install:
        install.serve(support.HTTPS_ONLY)
        yield install


async def test_new_tables_are_private_and_policy_is_tenant_scoped(admin_session):
    for table in ("account_passkeys", "mfa_recovery_codes", "organization_mfa"):
        row = (
            await admin_session.execute(
                text("""
            SELECT relrowsecurity,relforcerowsecurity,
              has_table_privilege('app_user',oid,'SELECT,INSERT,UPDATE,DELETE'),
              has_table_privilege('poller_user',oid,'SELECT,INSERT,UPDATE,DELETE'),
              has_table_privilege('tod_service',oid,'SELECT'),
              has_table_privilege('tod_service',oid,'TRUNCATE')
            FROM pg_class WHERE relname=:table AND relnamespace='public'::regnamespace
        """),
                {"table": table},
            )
        ).one()
        assert tuple(row) == (True, True, False, False, True, False)


async def test_first_key_requires_fresh_proof_and_one_challenge(site, admin_session, monkeypatch):
    person = await account(site, admin_session)
    web = person.web
    info = (await web.get(AUTH + "mfa")).json()
    assert info["available"] and info["passkeys"] == [] and info["policy"] == "optional"
    before = web.cookies.get(support.REFRESH_COOKIE)
    assert (await manage(person, "policy", policy="everyone")).status_code == 409
    token = await proof(person, "mfa-add")
    params = {"action": "add", "reauth_token": token}
    start = pending(await web.post(AUTH + "mfa/manage", json=params), "create")
    assert (await web.post(AUTH + "mfa/manage", json=params)).status_code == 403
    dummy = simulated_authenticator(monkeypatch)
    saved = await finish(web, start, dummy, name="Desk")
    assert saved.status_code == 200
    assert (await finish(web, start, dummy, name="Desk")).status_code == 403
    codes = saved.json()["recovery_codes"]
    info = (await web.get(AUTH + "mfa")).json()
    assert info["passkeys"][0]["name"] == "Desk"
    assert info["recovery_count"] == len(codes) == 8
    assert dummy["id"] not in json.dumps(info)
    hashes = (
        (
            await admin_session.execute(
                text("SELECT digest FROM mfa_recovery_codes WHERE user_id=:u"),
                {"u": person.user.id},
            )
        )
        .scalars()
        .all()
    )
    assert len(set(hashes)) == 8 and all(len(h) == 32 for h in hashes)
    audits = (
        await admin_session.execute(
            text("SELECT action, details FROM audit_logs WHERE user_id=:u"), {"u": person.user.id}
        )
    ).all()
    assert any(a[0] == "mfa_passkey_added" for a in audits)
    assert all(code not in str(audits) and code not in str(info) for code in codes)
    assert (await web.post(AUTH + "refresh", json={"refresh_token": before})).status_code == 401
    assert (await web.post(AUTH + "refresh")).status_code == 200
    assert (
        await web.post(
            AUTH + "refresh", json={"refresh_token": auth.create_refresh_token(person.user.id)}
        )
    ).status_code == 401


async def test_srp_withholds_tokens_and_key_material_through_mfa(site, admin_session, monkeypatch):
    person = await account(site, admin_session)
    dummy = simulated_authenticator(monkeypatch)
    await enroll(person, dummy)
    web = await browser(site)
    start = await srp(person, web=web)
    assert start.json()["server_proof"]
    prompt = pending(start, "verify")
    assert prompt["options"]["userVerification"] == "required"
    assert web.cookies.get(support.ACCESS_COOKIE) is None
    assert (await web.get(AUTH + "me")).status_code == 401
    answers = await asyncio.gather(finish(web, prompt, dummy), finish(web, prompt, dummy))
    assert sorted(r.status_code for r in answers) == [200, 403]
    final = next(r for r in answers if r.status_code == 200)
    assert final.json()["encrypted_key_set"]["encrypted_private_key"]
    assert "refresh_token" not in final.json()
    assert "HttpOnly" in support.set_cookie(final, support.REFRESH_COOKIE)
    assert (await web.get(AUTH + "me")).status_code == 200
    await proof(person, "change-password", dummy)
    await proof(person, "delete-account", dummy)


async def test_recovery_replaces_keys_and_codes_only_after_verified_registration(
    site, admin_session, monkeypatch
):
    person = await account(site, admin_session)
    initial = simulated_authenticator(monkeypatch)
    codes = await enroll(person, initial)
    web = await browser(site)
    a = pending(await srp(person, web=web), "verify")
    denied = await finish(web, a, recovery_code=secrets.token_hex(16))
    assert denied.status_code == 403 and "set-cookie" not in denied.headers
    a = pending(await srp(person, web=web), "verify")
    step = pending(await finish(web, a, recovery_code=codes[0]), "replace")
    assert (await person.web.get(AUTH + "mfa")).json()["recovery_count"] == 8
    new = simulated_authenticator(monkeypatch)
    done = await finish(web, step, new, name="Replacement")
    assert done.status_code == 200 and not set(codes) & set(done.json()["recovery_codes"])
    assert (await person.web.get(AUTH + "me")).status_code == 401
    assert [k["name"] for k in (await web.get(AUTH + "mfa")).json()["passkeys"]] == ["Replacement"]
    a = pending(await srp(person, web=web), "verify")
    assert (await finish(web, a, recovery_code=codes[0])).status_code == 403


async def test_policy_applies_only_to_real_organization_and_enrolls_before_access(
    site, admin_session, monkeypatch
):
    person = await account(site, admin_session)
    tenant = person.user.tenant_id
    operator = await account(site, admin_session, "operator", tenant)
    viewer = await account(site, admin_session, "viewer", tenant)
    other = await account(site, admin_session, "operator")
    global_admin = await account(site, admin_session, "super_admin")
    dummy = simulated_authenticator(monkeypatch)
    await enroll(person, dummy)
    assert (await manage(person, "policy", dummy, policy="privileged")).status_code == 200
    for member in (viewer, other, global_admin):
        assert (await srp(member)).json().get("access_token")
        assert not (await member.web.get(AUTH + "mfa")).json()["can_set_policy"]
    assert (await manage(viewer, "policy", policy="optional")).status_code == 403
    assert (await operator.web.post(AUTH + "refresh")).status_code == 401
    prompt = pending(await srp(operator), "create")
    created = await finish(
        operator.web, prompt, simulated_authenticator(monkeypatch), name="Field key"
    )
    assert created.status_code == 200 and created.json()["recovery_codes"]
    assert (await operator.web.get(AUTH + "me")).status_code == 200
    simulated_authenticator(monkeypatch)
    info = (await person.web.get(AUTH + "mfa")).json()
    assert info["required"] and info["policy"] == "privileged"
    assert (
        await person.web.post(
            AUTH + "mfa/manage",
            json={
                "action": "policy",
                "tenant_id": str(uuid.uuid4()),
                "policy": "everyone",
                "reauth_token": secrets.token_hex(32),
            },
        )
    ).status_code == 422


async def test_cannot_remove_another_users_key_or_last_required_key(
    site, admin_session, monkeypatch
):
    person = await account(site, admin_session)
    dummy = simulated_authenticator(monkeypatch)
    codes = await enroll(person, dummy)
    info = (await person.web.get(AUTH + "mfa")).json()
    key = info["passkeys"][0]["id"]
    assert (await manage(person, "policy", dummy, policy="everyone")).status_code == 200
    assert (await manage(person, "remove", dummy, key_id=key)).status_code == 409
    # Distinct browser address keeps each real rate limit in place.
    fresh = await browser(site)
    fresh.cookies.update(person.web.cookies)
    person.web = fresh
    assert (await manage(person, "remove", dummy, key_id=str(uuid.uuid4()))).status_code == 404
    result = await manage(person, "codes", dummy)
    assert result.status_code == 200
    assert not set(result.json()["recovery_codes"]) & set(codes)
    assert (await manage(person, "policy", dummy, policy="optional")).status_code == 200
    assert (await manage(person, "remove", dummy, key_id=key)).status_code == 200
    info = (await fresh.get(AUTH + "mfa")).json()
    assert info["passkeys"] == [] and info["recovery_count"] == 0


async def test_real_verifier_rejects_malformed_registration_and_untrusted_origin(
    site, admin_session
):
    person = await account(site, admin_session)
    prompt = pending(await manage(person, "add"), "create")
    fail = await finish(person.web, prompt, {"id": "invalid"})
    assert fail.status_code == 403 and "set-cookie" not in fail.headers
    token = await proof(person, "mfa-add")
    answer = await person.web.post(
        AUTH + "mfa/manage",
        headers={"Origin": "https://elsewhere.example.test"},
        json={"action": "add", "reauth_token": token},
    )
    assert answer.status_code == 403
    site.serve("https://192.0.2.4")
    assert not (await person.web.get(AUTH + "mfa")).json()["available"]


@pytest.mark.parametrize("change", ["logout", "deactivate", "role", "origin", "expiry"])
async def test_pending_factor_rechecks_identity_and_expiry(
    site, admin_session, monkeypatch, change
):
    person = await account(site, admin_session)
    dummy = simulated_authenticator(monkeypatch)
    await enroll(person, dummy)
    web = await browser(site)
    prompt = pending(await srp(person, web=web), "verify")
    if change == "logout":
        assert (await person.web.post(AUTH + "logout")).is_success
    elif change in {"deactivate", "role"}:
        clause = "is_active=false" if change == "deactivate" else "role='viewer'"
        await admin_session.execute(
            text(f"UPDATE users SET {clause} WHERE id=:u"), {"u": person.user.id}
        )
        await admin_session.commit()
    elif change == "origin":
        web.headers["Origin"] = "https://other.example.test"
    else:
        redis = await auth.get_redis()
        key = "mfa:" + prompt["challenge_id"]
        assert 0 < await redis.ttl(key) <= 120
        await redis.delete(key)
    denied = await finish(web, prompt, dummy)
    assert denied.status_code == 403 and "set-cookie" not in denied.headers


async def test_password_reset_retains_mfa_and_setup_restriction(site, admin_session, monkeypatch):
    person = await account(site, admin_session)
    dummy = simulated_authenticator(monkeypatch)
    await enroll(person, dummy)
    token = await support.add_reset_link(admin_session, person.user.id)
    web = await browser(site)
    reset = await web.post(
        AUTH + "reset-password", json={"token": token, "new_password": support.NEW_PASSWORD}
    )
    assert reset.status_code == 200
    prompt = pending(
        await support.password_sign_in(web, person.user.email, support.NEW_PASSWORD), "verify"
    )
    limited = await finish(web, prompt, dummy)
    assert limited.json()["auth_upgrade_required"]
    assert support.set_cookie(limited, support.REFRESH_COOKIE) is None
    assert (await web.get(AUTH + "mfa")).status_code == 403
    registered, identity = await support.register_setup(
        web, person.user.email, support.NEW_PASSWORD
    )
    assert registered.status_code == 200
    pending(await support.srp_sign_in(web, person.user.email, identity), "verify")


async def test_api_key_does_not_grant_factor_management(site, admin_session):
    person = await account(site, admin_session)
    created = await person.web.post(
        f"/api/tenants/{person.user.tenant_id}/api-keys",
        json={"name": "integration fixture", "scopes": ["devices:read"]},
    )
    assert created.status_code == 201
    service = await browser(site)
    token = created.json()["key"]
    assert (await service.get(AUTH + "mfa", headers={"X-API-Key": token})).status_code == 401
    service.headers.update(support.bearer(token))
    assert (await service.get(f"/api/tenants/{person.user.tenant_id}/devices")).status_code == 200
    assert (await service.get(AUTH + "mfa")).status_code == 403
    request = {"action": "add", "reauth_token": secrets.token_urlsafe(32)}
    assert (await service.post(AUTH + "mfa/manage", json=request)).status_code == 403


async def test_second_key_preserves_codes_and_proofs_cannot_switch_actions(
    site, admin_session, monkeypatch
):
    person = await account(site, admin_session)
    first = simulated_authenticator(monkeypatch)
    await enroll(person, first)
    token = await proof(person, "change-password", first)
    assert (
        await person.web.post(AUTH + "mfa/manage", json={"reauth_token": token, "action": "add"})
    ).status_code == 403
    prompt = pending(await manage(person, "add", first), "create")
    second = simulated_authenticator(monkeypatch)
    done = await finish(person.web, prompt, second, name="Spare")
    assert done.status_code == 200 and "recovery_codes" not in done.json()
    settings = (await person.web.get(AUTH + "mfa")).json()
    assert len(settings["passkeys"]) == 2 and settings["recovery_count"] == 8
    await proof(person, "change-password", second)


async def test_failed_audit_cannot_activate_a_key(site, admin_session, monkeypatch):
    from app.services import mfa

    person = await account(site, admin_session)
    prompt = pending(await manage(person, "add"), "create")
    dummy = simulated_authenticator(monkeypatch)

    async def unavailable(*args, **kwargs):
        assert kwargs["transactional"] and kwargs["required"]
        raise RuntimeError("no audit storage")

    monkeypatch.setattr(mfa, "log_action", unavailable)
    with pytest.raises(RuntimeError, match="no audit storage"):
        await finish(person.web, prompt, dummy, name="Unconfirmed")
    settings = (await person.web.get(AUTH + "mfa")).json()
    assert settings["passkeys"] == [] and settings["recovery_count"] == 0
