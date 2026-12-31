"""A single device may only be given a credential profile of its own kind, as bulk add requires."""

import uuid

import pytest
from sqlalchemy import text
from unittest.mock import AsyncMock

from app.services import device as device_service

pytestmark = pytest.mark.integration


def mismatch(profile, device):
    return {
        "detail": f"Credential profile type '{profile}' is not compatible with device_type '{device}'"
    }


@pytest.fixture
async def world(admin_session, auth_headers_factory, monkeypatch):
    """Two organizations; the first has one profile of each kind and one device of each kind."""
    probes = [AsyncMock(), AsyncMock()]
    monkeypatch.setattr(device_service, "validate_routeros_connectivity", probes[0])
    monkeypatch.setattr(device_service, "_require_tcp_reachable", probes[1])
    owner = await auth_headers_factory(admin_session, role="operator")
    other = await auth_headers_factory(admin_session, role="tenant_admin")
    made = {}
    for tenant, names in ((owner, ("routeros", "snmp_v2c", "snmp_v3")), (other, ("theirs",))):
        for name in names:
            made[name] = uuid.uuid4()
            await admin_session.execute(
                text("""INSERT INTO credential_profiles (id, tenant_id, name, credential_type)
                        VALUES (:id, :tenant, :name, :kind)"""),
                {
                    "id": made[name],
                    "tenant": uuid.UUID(tenant["tenant_id"]),
                    "name": f"{name}-{made[name].hex[:6]}",
                    "kind": "snmp_v2c" if name == "theirs" else name,
                },
            )
    for kind, last in (("router", 41), ("snmp", 42), ("old", 43)):
        made[kind] = uuid.uuid4()
        await admin_session.execute(
            text("""INSERT INTO devices
                (id,tenant_id,hostname,ip_address,device_type,status,api_port,api_ssl_port,
                 credential_profile_id)
                VALUES (:id,:tenant,:name,:address,:type,'online',8728,8729,:profile)"""),
            {
                "id": made[kind],
                "tenant": uuid.UUID(owner["tenant_id"]),
                "name": f"{kind}-{made[kind].hex[:8]}",
                "address": f"192.0.2.{last}",
                "type": "routeros" if kind == "router" else "snmp",
                # Stored before the check existed: an SNMP device holding a RouterOS profile.
                "profile": made["routeros"] if kind == "old" else None,
            },
        )
    await admin_session.commit()
    return owner, other, made, probes


async def profile_of(admin_session, device):
    return await admin_session.scalar(
        text("SELECT credential_profile_id FROM devices WHERE id = :id"), {"id": device}
    )


async def test_create_refuses_a_profile_of_another_kind(world, client, admin_session):
    owner, other, made, probes = world
    base = f"/api/tenants/{owner['tenant_id']}/devices"

    async def create(address, kind, profile):
        body = {"ip_address": address, "device_type": kind, "credential_profile_id": str(profile)}
        return await client.post(base, json=body, headers=owner["headers"])

    refused = await create("192.0.2.51", "snmp", made["routeros"])
    assert (refused.status_code, refused.json()) == (400, mismatch("routeros", "snmp"))
    refused = await create("192.0.2.52", "routeros", made["snmp_v2c"])
    assert (refused.status_code, refused.json()) == (400, mismatch("snmp_v2c", "routeros"))
    # Refused before any connection to the address.
    assert [probe.await_count for probe in probes] == [0, 0]
    assert (await create("192.0.2.53", "snmp", made["theirs"])).status_code == 404
    stored = await admin_session.scalar(
        text("SELECT count(*) FROM devices WHERE ip_address LIKE '192.0.2.5_' AND tenant_id = :t"),
        {"t": uuid.UUID(owner["tenant_id"])},
    )
    assert stored == 0

    accepted = await create("192.0.2.54", "snmp", made["snmp_v3"])
    assert accepted.status_code == 201, accepted.text
    assert await profile_of(admin_session, uuid.UUID(accepted.json()["id"])) == made["snmp_v3"]


async def test_update_refuses_a_profile_of_another_kind(world, client, admin_session):
    owner, other, made, probes = world

    async def assign(device, profile):
        return await client.put(
            f"/api/tenants/{owner['tenant_id']}/devices/{made[device]}",
            json={"credential_profile_id": str(made[profile])},
            headers=owner["headers"],
        )

    refused = await assign("snmp", "routeros")
    assert (refused.status_code, refused.json()) == (400, mismatch("routeros", "snmp"))
    refused = await assign("router", "snmp_v3")
    assert (refused.status_code, refused.json()) == (400, mismatch("snmp_v3", "routeros"))
    assert (await assign("snmp", "theirs")).status_code == 404
    assert await profile_of(admin_session, made["snmp"]) is None
    assert await profile_of(admin_session, made["router"]) is None

    assert (await assign("snmp", "snmp_v2c")).status_code == 200
    assert (await assign("router", "routeros")).status_code == 200
    assert await profile_of(admin_session, made["snmp"]) == made["snmp_v2c"]
    assert await profile_of(admin_session, made["router"]) == made["routeros"]


async def test_a_mismatch_stored_earlier_is_left_alone(world, client, admin_session):
    owner, other, made, probes = world
    renamed = await client.put(
        f"/api/tenants/{owner['tenant_id']}/devices/{made['old']}",
        json={"hostname": "renamed-demo"},
        headers=owner["headers"],
    )
    assert renamed.status_code == 200, renamed.text
    assert await profile_of(admin_session, made["old"]) == made["routeros"]
    # How such rows are found.
    found = await admin_session.execute(
        text("""SELECT d.id FROM devices d JOIN credential_profiles p ON p.id = d.credential_profile_id
                WHERE d.tenant_id = :t
                  AND (d.device_type = 'routeros') <> (p.credential_type = 'routeros')"""),
        {"t": uuid.UUID(owner["tenant_id"])},
    )
    assert [row[0] for row in found] == [made["old"]]
