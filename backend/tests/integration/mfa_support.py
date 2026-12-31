"""Disposable browser identities for the interactive authentication tests."""

import secrets
from types import SimpleNamespace

from srptools import SRPClientSession

from tests.integration import setup_support as support

AUTH = "/api/auth/"
ORIGIN = {"Origin": support.HTTPS_ONLY}


async def browser(site):
    web = await site.browser()
    web.headers.update(ORIGIN)
    return web


async def account(site, db, role="tenant_admin", tenant=None):
    if role != "super_admin" and tenant is None:
        tenant = await support.add_tenant(db, "sign-in")
    user = await support.add_account(db, tenant, role)
    web = await browser(site)
    assert (await support.password_sign_in(web, user.email)).status_code == 200
    registered, identity = await support.register_setup(web, user.email)
    assert registered.status_code == 200
    login = await support.srp_sign_in(web, user.email, identity)
    assert login.status_code == 200
    return SimpleNamespace(user=user, identity=identity, web=web, login=login)


async def srp(person, purpose="login", web=None):
    client = web or person.web
    email = person.user.email
    init = await client.post(AUTH + "srp/init", json={"email": email, "purpose": purpose})
    assert init.status_code == 200
    session = SRPClientSession(person.identity)
    session.process(init.json()["server_public"], init.json()["salt"])
    proof = session.key_proof
    return await client.post(
        AUTH + "srp/verify?cookie_only=true",
        json={
            "email": email,
            "session_id": init.json()["session_id"],
            "client_public": session.public,
            "client_proof": proof if isinstance(proof, str) else proof.decode("ascii"),
        },
    )


def pending(response, kind):
    assert response.status_code == 200
    data = response.json()
    assert not (
        {"access_token", "refresh_token", "reauth_token", "encrypted_key_set"} & data.keys()
    )
    assert "set-cookie" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    assert data["mfa"]["action"] == kind
    return data["mfa"]


def simulated_authenticator(monkeypatch):
    """Stub the authenticator/library boundary only. Browser acceptance covers the real library."""
    import webauthn

    key = secrets.token_bytes(32)
    from webauthn.helpers import bytes_to_base64url

    def verify(
        *,
        credential,
        expected_origin,
        expected_rp_id,
        expected_challenge,
        require_user_verification,
        **kwargs,
    ):
        assert expected_origin == support.HTTPS_ONLY
        assert expected_rp_id == support.HOST
        assert require_user_verification and len(expected_challenge) >= 32
        assert credential["id"] == bytes_to_base64url(key)
        if "credential_public_key" in kwargs:
            assert kwargs["credential_public_key"] == key
        return SimpleNamespace(
            credential_id=key,
            credential_public_key=key,
            sign_count=0,
            new_sign_count=kwargs.get("credential_current_sign_count", 0) + 1,
            user_verified=True,
        )

    monkeypatch.setattr(webauthn, "verify_authentication_response", verify)
    monkeypatch.setattr(webauthn, "verify_registration_response", verify)
    return {
        "id": bytes_to_base64url(key),
        "rawId": bytes_to_base64url(key),
        "type": "public-key",
        "response": {},
    }


async def finish(web, prompt, credential=None, **extra):
    if credential:
        extra["credential"] = credential
    return await web.post(
        AUTH + "mfa/finish", json={"challenge_id": prompt["challenge_id"], **extra}
    )


async def proof(person, purpose, credential=None):
    first = await srp(person, purpose)
    if credential:
        first = await finish(person.web, pending(first, "verify"), credential)
    assert first.status_code == 200
    assert "set-cookie" not in first.headers
    assert not first.json().get("access_token")
    return first.json()["reauth_token"]


async def manage(person, action, credential=None, **kwargs):
    token = await proof(person, "mfa-" + action, credential)
    return await person.web.post(
        AUTH + "mfa/manage", json={"action": action, "reauth_token": token, **kwargs}
    )


async def enroll(person, credential):
    start = pending(await manage(person, "add"), "create")
    assert start["options"]["authenticatorSelection"]["userVerification"] == "required"
    registered = await finish(person.web, start, credential, name="First key")
    assert registered.status_code == 200
    return registered.json()["recovery_codes"]
