"""Two independent browsers on a disposable TOD instance. No live accounts or devices."""

import asyncio
import hashlib
import re
import secrets

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.services import auth, mfa
from tests.integration import setup_support as support
from tests.integration.mfa_support import (
    AUTH,
    account,
    browser,
    enroll,
    finish,
    pending,
    proof,
    simulated_authenticator,
)

pytestmark = pytest.mark.integration
PHONE = AUTH + "phone/"


@pytest_asyncio.fixture
async def site(service_engine, app_engine, monkeypatch):
    async with support.site(service_engine, app_engine, monkeypatch) as install:
        install.serve(support.HTTPS_ONLY)
        yield install


async def start(phone):
    response = await phone.post(PHONE + "start")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers
    data = response.json()
    assert data.pop("expires_in") == 120
    assert set(data) == {"code", "phone_secret"}
    assert re.fullmatch("[A-HJ-NP-Z2-9]{8}", data["code"])
    assert len(data["phone_secret"]) >= 43
    return data


async def approve(person, request, **params):
    return await person.web.post(
        PHONE + "approve",
        json={"code": request["code"], "account_id": str(person.user.id), **params},
    )


def redis_key(request):
    return "phone:" + hashlib.sha256(request["code"].encode()).hexdigest()


async def test_confirmation_issues_independent_cookies_once(site, admin_session):
    person = await account(site, admin_session, "viewer")
    phone = await browser(site)
    request = await start(phone)
    redis = await auth.get_redis()
    key = redis_key(request)
    assert 0 < await redis.ttl(key) <= 120
    assert request["phone_secret"] not in await redis.get(key)
    status = await phone.post(PHONE + "status", json=request)
    assert status.json() == {"state": "waiting"} and not phone.cookies
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 403
    assert (await approve(person, request)).status_code == 403
    wrong = await proof(person, "mfa-add")
    assert (await approve(person, request, reauth_token=wrong)).status_code == 403
    fresh = await proof(person, "phone")
    response = await approve(person, request, reauth_token=fresh)
    assert response.status_code == 200 and "set-cookie" not in response.headers
    assert set(response.json()) == {"message"}
    assert request["phone_secret"] not in await redis.get(key)
    assert 0 < await redis.ttl(key) <= 120
    status = await phone.post(PHONE + "status", json=request)
    assert status.headers["cache-control"] == "no-store"
    assert status.json() == {"state": "approved", "email": person.user.email}
    assert not phone.cookies
    accepted = await phone.post(PHONE + "finish", json=request)
    assert accepted.status_code == 200 and set(accepted.json()) == {"message"}
    assert accepted.headers["cache-control"] == "no-store"
    cookies = accepted.headers.get_list("set-cookie")
    assert len(cookies) == 2 and all("HttpOnly" in c and "Secure" in c for c in cookies)
    assert phone.cookies[support.REFRESH_COOKIE] != person.web.cookies[support.REFRESH_COOKIE]
    assert (await phone.get(AUTH + "me")).json()["email"] == person.user.email
    assert (await phone.post(AUTH + "refresh")).is_success
    assert (await person.web.get(AUTH + "me")).is_success
    assert await redis.get(key) is None
    assert (await (await browser(site)).post(PHONE + "finish", json=request)).status_code == 403
    another = await start(await browser(site))
    assert (await approve(person, another, reauth_token=fresh)).status_code == 403
    events = (
        await admin_session.execute(
            text(
                "SELECT action,details FROM audit_logs WHERE user_id=:u AND action LIKE 'phone_%'"
            ),
            {"u": person.user.id},
        )
    ).all()
    assert sorted(e.action for e in events) == ["phone_approved", "phone_signed_in"]
    assert all(value not in str(events) for value in request.values())


async def test_enrolled_person_approves_one_exact_phone_with_passkey(
    site, admin_session, monkeypatch
):
    person = await account(site, admin_session)
    key = simulated_authenticator(monkeypatch)
    codes = await enroll(person, key)
    phone = await browser(site)
    request = await start(phone)
    other = await start(await browser(site))
    first = pending(await approve(person, request), "verify")
    assert not first["can_recover"]
    assert (await finish(person.web, first, key)).status_code == 403
    prompt = pending(await approve(person, request), "verify")
    answer = {"challenge_id": prompt["challenge_id"], "credential": key}
    assert (await approve(person, other, answer=answer)).status_code == 403
    assert (await phone.post(PHONE + "status", json=request)).json() == {"state": "waiting"}
    prompt = pending(await approve(person, request), "verify")
    answer = {"challenge_id": prompt["challenge_id"], "credential": key}
    result = await approve(person, request, answer=answer)
    assert result.status_code == 200 and "set-cookie" not in result.headers
    assert set(result.json()) == {"message"}
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 200
    assert (await phone.post(AUTH + "refresh")).status_code == 200
    assert (await person.web.get(AUTH + "mfa")).json()["recovery_count"] == len(codes)


async def test_passkey_request_has_no_recovery_or_srp_substitute(site, admin_session, monkeypatch):
    person = await account(site, admin_session)
    fresh = await proof(person, "phone")
    codes = await enroll(person, simulated_authenticator(monkeypatch))
    phone = await browser(site)
    request = await start(phone)
    assert (await approve(person, request, reauth_token=fresh)).status_code == 403
    prompt = pending(await approve(person, request), "verify")
    answer = {"challenge_id": prompt["challenge_id"], "recovery_code": codes[0]}
    assert (await approve(person, request, answer=answer)).status_code == 403
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 403
    assert (await person.web.get(AUTH + "mfa")).json()["recovery_count"] == 8


@pytest.mark.parametrize("change", ["sign_out", "deactivate", "role", "policy", "expiry", "cancel"])
async def test_recheck_before_issuing_phone_cookies(site, admin_session, change):
    person = await account(site, admin_session)
    phone = await browser(site)
    request = await start(phone)
    fresh = await proof(person, "phone")
    assert (await approve(person, request, reauth_token=fresh)).status_code == 200
    if change == "sign_out":
        assert (await person.web.post(AUTH + "logout")).is_success
    elif change in ("deactivate", "role"):
        clause = "is_active=false" if change == "deactivate" else "role='operator'"
        await admin_session.execute(
            text(f"UPDATE users SET {clause} WHERE id=:u"), {"u": person.user.id}
        )
        await admin_session.commit()
    elif change == "policy":
        await admin_session.execute(
            text("INSERT INTO organization_mfa(tenant_id,policy) VALUES (:t,'everyone')"),
            {"t": person.user.tenant_id},
        )
        await admin_session.commit()
    elif change == "expiry":
        redis = await auth.get_redis()
        await redis.delete(redis_key(request))
    else:
        assert (await phone.post(PHONE + "cancel", json=request)).is_success
    for action in ("status", "finish"):
        response = await phone.post(PHONE + action, json=request)
        assert response.status_code == 403 and "set-cookie" not in response.headers
        assert person.user.email not in response.text


async def test_only_one_completion_and_no_confirmation_before_approval(site, admin_session):
    person = await account(site, admin_session)
    phone = await browser(site)
    request = await start(phone)
    assert (await approve(person, request, reauth_token=await proof(person, "phone"))).is_success
    other = await browser(site)
    results = await asyncio.gather(
        phone.post(PHONE + "finish", json=request), other.post(PHONE + "finish", json=request)
    )
    assert sorted(r.status_code for r in results) == [200, 403]
    assert sum("set-cookie" in r.headers for r in results) == 1


async def test_owner_only_even_after_approval(site, admin_session):
    person = await account(site, admin_session)
    phone = await browser(site)
    request = await start(phone)
    assert (await approve(person, request, reauth_token=await proof(person, "phone"))).is_success
    different = {**request, "phone_secret": secrets.token_urlsafe(32)}
    for action in ("status", "cancel", "finish"):
        response = await phone.post(PHONE + action, json=different)
        assert response.status_code == 403 and person.user.email not in response.text
    assert (await phone.post(PHONE + "cancel", json=request)).is_success
    assert not phone.cookies


async def test_cancel_before_approval_and_unavailable_audit(site, admin_session, monkeypatch):
    person = await account(site, admin_session)
    phone = await browser(site)
    request = await start(phone)
    assert (await phone.post(PHONE + "cancel", json=request)).is_success
    assert (
        await approve(person, request, reauth_token=await proof(person, "phone"))
    ).status_code == 403

    async def fail(*args, **kwargs):
        assert kwargs["transactional"] and kwargs["required"]
        raise RuntimeError("no audit storage")

    request = await start(phone)
    fresh = await proof(person, "phone")
    monkeypatch.setattr(mfa, "log_action", fail)
    with pytest.raises(RuntimeError, match="no audit storage"):
        await approve(person, request, reauth_token=fresh)
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 403


async def test_only_human_sessions_and_same_secure_address(site, admin_session):
    person = await account(site, admin_session)
    phone = await browser(site)
    request = await start(phone)
    assert (
        await phone.post(
            PHONE + "approve", json={"code": request["code"], "account_id": str(person.user.id)}
        )
    ).status_code == 401
    created = await person.web.post(
        f"/api/tenants/{person.user.tenant_id}/api-keys",
        json={"name": "synthetic devices", "scopes": ["devices:read"]},
    )
    assert created.status_code == 201
    api_client = await browser(site)
    api_client.headers.update(support.bearer(created.json()["key"]))
    assert (
        await api_client.post(
            PHONE + "approve", json={"code": request["code"], "account_id": str(person.user.id)}
        )
    ).status_code == 403
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert (await phone.post(PHONE + "start", headers=headers)).status_code == 403
    for action in ("status", "cancel", "finish"):
        assert (await phone.post(PHONE + action, json=request, headers=headers)).status_code == 403
    assert (
        await person.web.post(
            PHONE + "approve",
            json={"code": request["code"], "account_id": str(person.user.id)},
            headers=headers,
        )
    ).status_code == 403
    site.serve(support.WITH_PLAIN_HTTP)
    assert (await phone.post(PHONE + "start")).status_code == 403


async def test_bad_inputs_bounded_starts_and_no_automatic_requests(site):
    phone = await browser(site)
    assert (await phone.get(PHONE + "start")).status_code == 405
    request = await start(phone)
    for bad in ({"code": "A" * 9}, {"phone_secret": "-" * 1024}, {"other": 1}):
        assert (await phone.post(PHONE + "status", json={**request, **bad})).status_code == 422
    for _ in range(4):
        await start(phone)
    assert (await phone.post(PHONE + "start")).status_code == 429


async def test_no_silent_switch_of_desktop_or_phone_account(site, admin_session):
    desktop = await account(site, admin_session)
    another = await account(site, admin_session, role="viewer")
    phone = await browser(site)
    request = await start(phone)
    assert (await desktop.web.post(PHONE + "start")).status_code == 409
    fresh = await proof(desktop, "phone")
    mismatch = await desktop.web.post(
        PHONE + "approve",
        json={"account_id": str(another.user.id), "code": request["code"], "reauth_token": fresh},
    )
    assert mismatch.status_code == 403
    assert (await approve(desktop, request, reauth_token=fresh)).is_success
    assert (await another.web.post(PHONE + "finish", json=request)).status_code == 409
    assert (await another.web.get(AUTH + "me")).json()["email"] == another.user.email
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 200
    assert (await phone.get(AUTH + "me")).json()["email"] == desktop.user.email


async def test_only_one_desktop_can_approve_even_across_organizations(site, admin_session):
    people = [await account(site, admin_session) for _ in range(2)]
    phone = await browser(site)
    request = await start(phone)
    tokens = [await proof(person, "phone") for person in people]
    responses = await asyncio.gather(
        *(approve(person, request, reauth_token=token) for person, token in zip(people, tokens))
    )
    assert sorted(r.status_code for r in responses) == [200, 403]
    winner = people[next(i for i, r in enumerate(responses) if r.status_code == 200)]
    status = await phone.post(PHONE + "status", json=request)
    assert status.json() == {"state": "approved", "email": winner.user.email}
    assert (await phone.post(PHONE + "finish", json=request)).is_success
    profile = (await phone.get(AUTH + "me")).json()
    assert profile["tenant_id"] == str(winner.user.tenant_id)


async def test_no_phone_sign_in_in_place_of_required_enrollment(site, admin_session):
    desktop = await account(site, admin_session)
    token = await proof(desktop, "phone")
    await admin_session.execute(
        text("INSERT INTO organization_mfa(tenant_id,policy) VALUES (:t,'privileged')"),
        {"t": desktop.user.tenant_id},
    )
    await admin_session.commit()
    phone = await browser(site)
    request = await start(phone)
    assert (await approve(desktop, request, reauth_token=token)).status_code == 403
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 403


async def test_no_audit_no_phone_session(site, admin_session, monkeypatch):
    person = await account(site, admin_session)
    phone = await browser(site)
    request = await start(phone)
    assert (await approve(person, request, reauth_token=await proof(person, "phone"))).is_success

    async def fail(*args, **kwargs):
        assert kwargs["required"] and kwargs["transactional"]
        raise RuntimeError("cannot record phone sign-in")

    monkeypatch.setattr(mfa, "log_action", fail)
    with pytest.raises(RuntimeError, match="cannot record phone sign-in"):
        await phone.post(PHONE + "finish", json=request)
    assert not phone.cookies
    assert (await phone.post(PHONE + "finish", json=request)).status_code == 403


async def test_pending_setup_cannot_be_replaced_by_phone_sign_in(site, admin_session):
    tenant = await support.add_tenant(admin_session, "setup")
    user = await support.add_account(admin_session, tenant, "viewer")
    phone = await browser(site)
    request = await start(phone)
    assert (await support.password_sign_in(phone, user.email)).status_code == 200
    for action in ("start", "finish"):
        response = await phone.post(PHONE + action, json=request)
        assert response.status_code == 403
        assert "setup" in response.json()["detail"]
        assert "set-cookie" not in response.headers
