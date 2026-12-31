"""Creating a shared credential, as the Add device screen does, against the real schema.

An operator may create one. The answer and later reads never carry the secret, the
creation is recorded with who did it, and a viewer or another organization is refused.
"""

import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.services import credential_profile_service

pytestmark = pytest.mark.integration

SECRET = "example-community-not-real"
BODY = {"name": "Access switches", "credential_type": "snmp_v2c", "community": SECRET}


@pytest.fixture(autouse=True)
def sealed(monkeypatch):
    """Stands in for the encryption service, which the test stack does not run."""
    seal = AsyncMock(return_value="vault:v1:fixture")
    monkeypatch.setattr(credential_profile_service, "encrypt_credentials_transit", seal)
    return seal


async def _profiles(session, tenant_id):
    rows = await session.execute(
        text("SELECT id::text, name FROM credential_profiles WHERE tenant_id = :t"),
        {"t": tenant_id},
    )
    return rows.all()


async def test_operator_creates_a_credential_and_the_secret_is_never_returned(
    client, auth_headers_factory, admin_session, sealed
):
    operator = await auth_headers_factory(admin_session, role="operator")
    base = f"/api/tenants/{operator['tenant_id']}/credential-profiles"

    made = await client.post(base, headers=operator["headers"], json=BODY)

    assert made.status_code == 201, made.text
    assert SECRET not in made.text
    profile_id = made.json()["id"]
    assert made.json()["name"] == "Access switches"
    assert made.json()["credential_type"] == "snmp_v2c"
    # The secret went to the encryption service and nowhere else.
    assert SECRET in sealed.await_args.args[0]
    for path in (base, f"{base}/{profile_id}"):
        read = await client.get(path, headers=operator["headers"])
        assert read.status_code == 200 and SECRET not in read.text
    stored = (
        await admin_session.execute(
            text("SELECT CAST(p AS text) FROM credential_profiles p WHERE id = :id"),
            {"id": profile_id},
        )
    ).scalar_one()
    assert SECRET not in stored


async def test_creating_a_credential_writes_one_audit_row_without_the_secret(
    client, auth_headers_factory, admin_session
):
    operator = await auth_headers_factory(admin_session, role="operator")
    base = f"/api/tenants/{operator['tenant_id']}/credential-profiles"

    made = await client.post(base, headers=operator["headers"], json=BODY)
    assert made.status_code == 201, made.text

    audit = (
        await admin_session.execute(
            text("""
                SELECT user_id::text, resource_type, resource_id, CAST(a AS text)
                FROM audit_logs a
                WHERE tenant_id = :tenant AND action = 'credential_profile.create'
            """),
            {"tenant": operator["tenant_id"]},
        )
    ).all()
    assert len(audit) == 1
    who, kind, target, whole_row = audit[0]
    assert who == operator["user_id"]
    assert (kind, target) == ("credential_profile", made.json()["id"])
    assert SECRET not in whole_row


async def test_a_viewer_and_another_organization_cannot_create_a_credential(
    client, auth_headers_factory, admin_session
):
    operator = await auth_headers_factory(admin_session, role="operator")
    tenant_id = uuid.UUID(operator["tenant_id"])
    viewer = await auth_headers_factory(admin_session, role="viewer", existing_tenant_id=tenant_id)
    outsider = await auth_headers_factory(admin_session, role="operator")
    base = f"/api/tenants/{tenant_id}/credential-profiles"

    assert (await client.post(base, headers=viewer["headers"], json=BODY)).status_code == 403
    assert (await client.post(base, headers=outsider["headers"], json=BODY)).status_code in (
        403,
        404,
    )
    assert (await client.post(base, json=BODY)).status_code == 401
    assert await _profiles(admin_session, tenant_id) == []
    logged = await admin_session.execute(
        text("SELECT count(*) FROM audit_logs WHERE tenant_id = :t"), {"t": tenant_id}
    )
    assert logged.scalar_one() == 0
