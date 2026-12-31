"""Run directly inside an offline staging container or via pytest."""

import asyncio
from copy import deepcopy
from uuid import uuid4

from fastapi import HTTPException
from app.integrations import site_operations as ops, unifi_config as cfg


async def simulate():
    store = {path: {} for path in cfg.PATHS.values()}
    n, z, t = [str(uuid4()) for _ in range(3)]
    store["networks"][n] = dict(id=n, name="existing")
    store["firewall/zones"][z] = dict(id=z, name="existing")
    source = dict(
        id=t,
        name="example",
        type="IOT_OPTIMIZED",
        network={"type": "NATIVE"},
        enabled=True,
        metadata={"origin": "USER_DEFINED"},
        securityConfiguration={"type": "WPA2_PERSONAL", "passphrase": "test-only"},
        hideName=False,
        uapsdEnabled=False,
        channel2gLockedTo6=False,
        dtimPeriod2gLockedTo3=False,
        multicastToUnicastConversionEnabled=False,
        clientIsolationEnabled=False,
    )
    store["wifi/broadcasts"][t] = source

    async def fake(adapter, path, **kw):
        if path.endswith("/references"):
            return {"referenceResources": []}
        if path in store:
            if kw.get("create"):
                uid = str(uuid4())
                item = dict(kw["network_update"], id=uid, metadata={"origin": "USER_DEFINED"})
                if path == "networks":
                    item["default"] = False
                if path == "acl-rules":
                    item["index"] = 1
                store[path][uid] = item
                return {"id": uid}
            return {"offset": 0, "data": list(store[path].values()), "totalCount": len(store[path])}
        base, uid = path.rsplit("/", 1)
        if kw.get("delete"):
            del store[base][uid]
            return {}
        if "network_update" in kw:
            old = store[base][uid]
            store[base][uid] = {
                **{
                    k: v
                    for k, v in old.items()
                    if k not in cfg.WRITABLE["wifi" if base == "wifi/broadcasts" else "firewall"]
                },
                **kw["network_update"],
            }
        return deepcopy(store[base][uid])

    original = cfg.site_request
    cfg.site_request = fake
    try:
        forms = {
            "networks": {"vlanId": 30},
            "zones": {},
            "lists": {"ports": "80,443"},
            "dns": {"name": "test.example", "address": "192.0.2.1"},
            "acl": {"network": n},
            "firewall": {
                "source.zoneId": z,
                "destination.zoneId": z,
                "protocol": "TCP",
                "ports": "80",
            },
            "wifi": {"network": n, "template": t, "revision": cfg.token("wifi", source)},
        }
        for kind, args in forms.items():
            uid = await ops.create_item(None, kind, {"name": "test", **args})
            d = await cfg.resource(None, kind, uid)
            assert not d.get("enabled")
            if kind in ("wifi", "firewall"):
                changes = (
                    {"network": "Native", "blackout": "MON 09:00-12:00, SUN ALL"}
                    if kind == "wifi"
                    else {
                        "protocol": "UDP",
                        "source.network": n,
                        "destination.ports": "80,443",
                        "states": "NEW",
                    }
                )
                await cfg.apply_changes(None, kind, uid, changes, cfg.token(kind, d))
                d = await cfg.resource(None, kind, uid)
                if kind == "firewall":
                    changes["destination.ports"] = "80, 443"
                assert changes.items() <= ops.extra(kind, d).items()
                if kind == "wifi":
                    assert d["securityConfiguration"] == source["securityConfiguration"]
                    await cfg.apply_changes(
                        None, kind, uid, {"blackout": "Off"}, cfg.token(kind, d)
                    )
                    d = await cfg.resource(None, kind, uid)
                    assert "blackoutScheduleConfiguration" not in d
            try:
                await ops.remove_item(None, kind, uid, "stale")
            except HTTPException as e:
                assert e.status_code == 409
            else:
                raise AssertionError("stale delete accepted")
            await ops.remove_item(None, kind, uid, cfg.token(kind, d))
            assert str(uid) not in store[cfg.PATHS[kind]]
        try:
            await ops.remove_item(None, "wifi", t, cfg.token("wifi", source))
        except HTTPException as e:
            assert e.status_code == 409
        else:
            raise AssertionError("active deletion")
    finally:
        cfg.site_request = original


def test_simulated_lifecycle():
    asyncio.run(simulate())
    for value in ("MON 25:00-27:00", "FRI 12:00-08:00", "SAT ALL, SAT ALL"):
        try:
            ops.schedule(value)
        except HTTPException:
            pass
        else:
            raise AssertionError("invalid schedule")


if __name__ == "__main__":
    test_simulated_lifecycle()
    print(
        "PASS: seven simulated create/delete cycles, stale and active deletion guards, assignments, schedule and firewall"
    )
