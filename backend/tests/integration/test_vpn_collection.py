"""Only enabled peers and owned aliases can receive a VPN source assignment."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.services.collector_control import snapshot


@pytest.mark.integration
@pytest.mark.asyncio
async def test_vpn_snapshot_peer_and_alias(
    admin_session, service_engine, create_test_tenant, create_test_device
):
    db = admin_session
    owner = await create_test_tenant(db)
    other = await create_test_tenant(db)
    peer = await create_test_device(db, owner.id, ip_address="192.0.2.11")
    target = await create_test_device(db, owner.id, ip_address="192.0.2.12")
    foreign = await create_test_device(db, other.id, ip_address="192.0.2.13")
    params = dict(
        owner=owner.id, device=peer.id, target=target.id, peer=uuid4(), placeholder=uuid4().hex
    )
    await db.execute(
        text("""INSERT INTO vpn_config(tenant_id,server_private_key,server_public_key,subnet_index,subnet,server_address,is_enabled)
        VALUES(:owner,''::bytea,:placeholder,1,'198.51.100.0/24','198.51.100.1/24',true)"""),
        params,
    )
    await db.execute(
        text("""INSERT INTO vpn_peers(id,tenant_id,device_id,peer_private_key,peer_public_key,assigned_ip)
        VALUES(:peer,:owner,:device,''::bytea,:placeholder,'198.51.100.2/24')"""),
        params,
    )
    await db.execute(
        text("""INSERT INTO vpn_targets(tenant_id,device_id,peer_id,name,address,alias,services)
        VALUES(:owner,:target,:peer,'fixture','192.0.2.12','198.51.100.254',ARRAY['logs'])"""),
        params,
    )
    for device, address, listener, protocol in [
        (peer, "198.51.100.2", "syslog", "syslog"),
        (target, "198.51.100.254", "syslog", "syslog"),
        (peer, "198.51.100.254", "trap", "trap"),
        (target, "198.51.100.2", "trap", "trap"),
        (foreign, "198.51.100.254", "netflow", "flow"),
        (target, "198.51.100.254", "sflow", "flow"),
        (peer, "198.51.100.7", "syslog", "syslog"),
    ]:
        await db.execute(
            text("""INSERT INTO telemetry_bindings
          (tenant_id,device_id,collector,path,listener,protocol,address,enabled)
          VALUES (:t,:d,'main','vpn',:listener,:protocol,CAST(:addr AS inet),true)"""),
            dict(
                t=device.tenant_id, d=device.id, listener=listener, protocol=protocol, addr=address
            ),
        )
    await db.commit()

    async def active():
        async with service_engine.connect() as conn:
            return sorted(
                (b["device_id"], b["address"]) for b in json.loads(await snapshot(conn))["bindings"]
            )

    direct = (str(peer.id), "198.51.100.2")
    alias = (str(target.id), "198.51.100.254")
    assert await active() == sorted([direct, alias])
    assert not await db.scalar(
        text("""SELECT has_table_privilege('app_user','telemetry_active_bindings','SELECT')
       OR has_table_privilege('poller_user','telemetry_active_bindings','SELECT')""")
    )
    key = await db.scalar(
        text(
            "SELECT id FROM telemetry_bindings WHERE address='198.51.100.254' AND protocol='syslog'"
        )
    )
    await db.execute(text("UPDATE vpn_targets SET services=ARRAY['ping']"))
    await db.commit()
    assert await active() == [direct]
    await db.execute(text("UPDATE vpn_peers SET is_enabled=false"))
    await db.commit()
    assert await active() == []

    async with service_engine.begin() as conn:
        await conn.execute(
            text("SELECT record_collector_gap(now(),now(),CAST(:drops AS jsonb))"),
            {
                "drops": json.dumps(
                    [
                        dict(
                            binding_id=str(key),
                            revision=1,
                            source="syslog",
                            reason="overload",
                            count=2,
                        )
                    ]
                )
            },
        )
    assert (
        await db.execute(
            text(
                "SELECT tenant_id,device_id,dropped_samples FROM ingest_gaps WHERE kind='collector_drop'"
            )
        )
    ).one() == (None, None, 2)
