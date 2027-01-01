"""SSH assignments must never overwrite a polling login or expose key material."""

import json
import secrets
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    PrivateFormat,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.errors import install_validation_error_handler
from app.services import credential_profile_service as profiles
from app.services import crypto, device

pytestmark = pytest.mark.integration


@pytest.fixture
async def lab(admin_session, auth_headers_factory, monkeypatch, test_app):
    install_validation_error_handler(test_app)
    owner = await auth_headers_factory(admin_session)
    tenant = uuid.UUID(owner["tenant_id"])
    audit = AsyncMock(return_value="sealed-audit")
    seal = AsyncMock(return_value="sealed-profile")
    probe = AsyncMock(return_value=None)
    monkeypatch.setattr(crypto, "encrypt_data_transit", audit)
    monkeypatch.setattr(profiles, "encrypt_credentials_transit", seal)
    monkeypatch.setattr(
        device, "encrypt_credentials_transit", AsyncMock(return_value="sealed-device")
    )
    monkeypatch.setattr(device, "validate_routeros_connectivity", probe)
    monkeypatch.setattr(device, "_require_tcp_reachable", AsyncMock())
    monkeypatch.setattr(
        device,
        "decrypt_credentials_hybrid",
        AsyncMock(
            return_value=json.dumps({"username": "poll-user", "password": secrets.token_hex()})
        ),
    )
    ids = {}
    for name, kind in [
        ("Polling", "routeros"),
        ("Key", "ssh_key"),
        ("Second", "ssh_key"),
    ]:
        ids[name] = str(
            await admin_session.scalar(
                text("""INSERT INTO credential_profiles
                (tenant_id, name, credential_type, encrypted_credentials_transit)
                VALUES (:tenant, :name, :kind, :sealed) RETURNING id"""),
                dict(tenant=tenant, name=name, kind=kind, sealed=f"sealed-{name}"),
            )
        )
    await admin_session.commit()
    return SimpleNamespace(
        base=f"/api/tenants/{tenant}",
        headers=owner["headers"],
        tenant=tenant,
        probe=probe,
        poll=ids["Polling"],
        key=ids["Key"],
        other=ids["Second"],
        seal=seal,
        audit=audit,
    )


async def add_router(client, lab, **fields):
    response = await client.post(
        f"{lab.base}/devices",
        headers=lab.headers,
        json={"ip_address": "192.0.2.41", "hostname": "East", **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_assign_rotate_and_clear_with_shared_polling(lab, client, admin_session):
    router = await add_router(
        client, lab, credential_profile_id=lab.poll, ssh_credential_profile_id=lab.key
    )
    assert router["ssh_credential_profile_id"] == lab.key
    assert router["credential_profile_id"] == lab.poll
    assert lab.probe.await_args.kwargs["username"] == "poll-user"
    url = f"{lab.base}/devices/{router['id']}"
    keys = f"{lab.base}/credential-profiles"
    key_url = f"{keys}/{lab.key}"
    for path in (url, key_url, f"{key_url}/devices", keys):
        response = await client.get(path, headers=lab.headers)
        assert response.status_code == 200 and "sealed-" not in response.text
    linked = await client.get(f"{key_url}/devices", headers=lab.headers)
    assert [item["id"] for item in linked.json()] == [router["id"]]
    listing = (await client.get(keys, headers=lab.headers)).json()["profiles"]
    assert {p["id"]: p["device_count"] for p in listing} == {
        lab.poll: 1,
        lab.key: 1,
        lab.other: 0,
    }
    assert (await client.get(key_url, headers=lab.headers)).json()["device_count"] == 1
    assignments = await client.get(f"{lab.base}/credential-assignments", headers=lab.headers)
    assert assignments.json()[0]["ssh_credential_profile_id"] == lab.key
    assert assignments.json()[0]["credential_profile_id"] == lab.poll
    assert "sealed-" not in assignments.text
    assert (await client.delete(key_url, headers=lab.headers)).status_code == 409

    for body, expected in [
        ({"hostname": "East edge"}, lab.key),
        ({"ssh_credential_profile_id": lab.other}, lab.other),
        ({"credential_profile_id": lab.key}, lab.key),  # Previously documented PUT
        ({"ssh_credential_profile_id": None}, None),
    ]:
        updated = await client.put(url, json=body, headers=lab.headers)
        assert updated.status_code == 200, updated.text
        assert updated.json()["credential_profile_id"] == lab.poll
        assert updated.json()["ssh_credential_profile_id"] == expected
        assert (await client.get(url, headers=lab.headers)).json()[
            "ssh_credential_profile_id"
        ] == expected
    assert (await client.delete(key_url, headers=lab.headers)).status_code == 204
    assert (
        await admin_session.scalar(
            text(
                "SELECT count(*) FROM audit_logs WHERE action = 'device_update' AND device_id = :id"
            ),
            {"id": router["id"]},
        )
        == 4
    )
    details = [json.loads(c.args[0]) for c in lab.audit.await_args_list]
    assert any(d.get("changes", {}).get("ssh_credential_profile_id") == lab.other for d in details)
    assert any(
        d.get("changes", {}).get("ssh_credential_profile_id", False) is None for d in details
    )


async def test_inline_login_survives_assignment_and_denied_edits(
    lab, client, admin_session, auth_headers_factory
):
    router = await add_router(client, lab, username="api-user", password=secrets.token_hex())
    url = f"{lab.base}/devices/{router['id']}"
    assert (
        await client.put(url, json={"ssh_credential_profile_id": lab.key}, headers=lab.headers)
    ).status_code == 200
    viewer = await auth_headers_factory(admin_session, role="viewer", existing_tenant_id=lab.tenant)
    outsider = await auth_headers_factory(admin_session)
    foreign = await admin_session.scalar(
        text(
            """INSERT INTO credential_profiles (tenant_id, name, credential_type)
           VALUES (:tenant, 'Key', 'ssh_key') RETURNING id"""
        ),
        {"tenant": outsider["tenant_id"]},
    )
    await admin_session.commit()
    for changes, who, status in [
        ({"ssh_credential_profile_id": str(foreign)}, lab.headers, 404),
        ({"ssh_credential_profile_id": lab.poll}, lab.headers, 400),
        ({"ssh_credential_profile_id": None}, viewer["headers"], 403),
        (
            {"credential_profile_id": lab.other, "ssh_credential_profile_id": None},
            lab.headers,
            400,
        ),
    ]:
        assert (await client.put(url, json=changes, headers=who)).status_code == status
    with pytest.raises(IntegrityError):
        await admin_session.execute(
            text("UPDATE devices SET ssh_credential_profile_id=:key WHERE id=:id"),
            {"key": foreign, "id": router["id"]},
        )
        await admin_session.flush()
        await admin_session.commit()
    await admin_session.rollback()
    row = (
        await admin_session.execute(
            text(
                "SELECT encrypted_credentials_transit, credential_profile_id, ssh_credential_profile_id::text "
                "FROM devices WHERE id=:id"
            ),
            {"id": router["id"]},
        )
    ).one()
    assert tuple(row) == ("sealed-device", None, lab.key)


async def test_ssh_profile_is_never_a_polling_credential(lab, client, admin_session):
    for fields in [
        {"credential_profile_id": lab.key},
        {
            "device_type": "snmp",
            "community": secrets.token_hex(),
            "ssh_credential_profile_id": lab.key,
        },
        {"credential_profile_id": lab.poll, "ssh_credential_profile_id": lab.poll},
    ]:
        resp = await client.post(
            f"{lab.base}/devices",
            headers=lab.headers,
            json={"ip_address": "198.51.100.12", **fields},
        )
        assert resp.status_code == 400, resp.text
    lab.probe.assert_not_awaited()
    assert await admin_session.scalar(text("SELECT COUNT(*) FROM devices")) == 0


def key_upload():
    phrase = secrets.token_hex()
    private = Ed25519PrivateKey.generate().private_bytes(
        Encoding.PEM, PrivateFormat.OpenSSH, BestAvailableEncryption(phrase.encode())
    )
    return {
        "username": "backup-user",
        "private_key": private.decode(),
        "key_passphrase": phrase,
    }


async def test_key_upload_replacement_and_safe_errors(lab, client, admin_session):
    base = f"{lab.base}/credential-profiles"
    upload = key_upload()
    fallback = secrets.token_hex()
    body = {
        "name": "Site backup",
        "credential_type": "ssh_key",
        "password": fallback,
        **upload,
    }
    bad = await client.post(base, headers=lab.headers, json={**body, "key_passphrase": fallback})
    assert bad.status_code == 422 and "passphrase" in bad.text.lower()
    lab.seal.assert_not_awaited()
    made = await client.post(base, headers=lab.headers, json=body)
    assert made.status_code == 201
    url = f"{base}/{made.json()['id']}"
    fingerprint = made.json()["ssh_public_key_fingerprint"]
    assert fingerprint.startswith("SHA256:")
    envelope = json.loads(lab.seal.await_args.args[0])
    assert envelope["password"] == fallback and "key_passphrase" not in envelope
    renamed = await client.put(url, headers=lab.headers, json={"name": "Nightly"})
    assert renamed.json()["ssh_public_key_fingerprint"] == fingerprint
    for fields in [
        {"username": "other"},
        {"private_key": upload["private_key"]},
        {"key_passphrase": fallback},
        {"password": fallback},
    ]:
        response = await client.put(url, headers=lab.headers, json=fields)
        assert response.status_code == 422 and fallback not in response.text
    assert lab.seal.await_count == 1
    replacement = key_upload()
    changed = await client.put(url, headers=lab.headers, json=replacement)
    assert changed.status_code == 200
    assert changed.json()["ssh_public_key_fingerprint"] != fingerprint
    assert "password" not in json.loads(lab.seal.await_args.args[0])
    assert lab.seal.await_count == 2
    for path, fields in [
        (url, {"credential_type": "routeros", "username": "api", "password": fallback}),
        (f"{base}/{lab.poll}", {"credential_type": "ssh_key", **replacement}),
    ]:
        assert (await client.put(path, headers=lab.headers, json=fields)).status_code == 409
    stored = await admin_session.scalar(
        text("SELECT string_agg(CAST(p AS text), '') FROM credential_profiles p")
    )
    audit = " ".join(c.args[0] for c in lab.audit.await_args_list)
    for item in (bad.text, made.text, renamed.text, changed.text, stored, audit):
        assert all(
            s not in item
            for s in (
                fallback,
                "OPENSSH PRIVATE KEY",
                upload["key_passphrase"],
                replacement["key_passphrase"],
            )
        )


async def test_unrecorded_assignment_is_rolled_back(lab, client, monkeypatch):
    from app.routers import devices

    router = await add_router(client, lab, credential_profile_id=lab.poll)
    url = f"{lab.base}/devices/{router['id']}"
    audit = AsyncMock(side_effect=RuntimeError("audit unavailable"))
    monkeypatch.setattr(devices, "log_action", audit)
    response = await client.put(
        url, headers=lab.headers, json={"ssh_credential_profile_id": lab.key}
    )
    assert response.status_code == 503
    assert audit.await_args.kwargs["required"] and audit.await_args.kwargs["transactional"]
    current = (await client.get(url, headers=lab.headers)).json()
    assert current["ssh_credential_profile_id"] is None
    assert current["credential_profile_id"] == lab.poll


async def test_key_input_is_bounded_before_encryption(lab, client):
    encoded = "x" * 65537
    body = {
        "name": "Test",
        "username": "backup",
        "credential_type": "ssh_key",
        "private_key": encoded,
    }
    response = await client.post(f"{lab.base}/credential-profiles", headers=lab.headers, json=body)
    assert response.status_code == 422 and "xxx" not in response.text
    lab.seal.assert_not_awaited()
