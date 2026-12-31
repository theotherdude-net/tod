import json
from datetime import timedelta
from uuid import uuid4
from unittest.mock import AsyncMock
import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.integrations.features import declared
from app.integrations.proxmox import Cluster, Proxmox, snapshot, bindings, IntegrationError
from app.integrations.observations import scope
from app.main import app
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers import integrations as routes


@pytest.fixture
def cluster(tmp_path):
    token = tmp_path / "token"
    token.write_text("operator@pve!test=test-token\n")
    token.chmod(0o600)
    return Cluster(
        tenant_id=uuid4(),
        id=uuid4(),
        label="Cluster A",
        origin="https://pve.test:8006",
        token_file=token,
    )


def mock(cluster, rows, seen=None):
    def get(request):
        assert request.method == "GET"
        assert str(request.url) == "https://pve.test:8006/api2/json/cluster/resources"
        assert request.headers["Authorization"] == "PVEAPIToken=operator@pve!test=test-token"
        if seen is not None:
            seen.append(1)
        return httpx.Response(200, json={"data": rows})

    return Proxmox(cluster, httpx.MockTransport(get))


NODE = dict(
    type="node", node="n1", id="node/n1", status="online", cpu=0, mem=120, maxmem=240, uptime=1000
)
VM = dict(
    type="qemu",
    node="n1",
    id="qemu/123",
    name="sample",
    status="running",
    cpu=0.123,
    uptime=1000,
    mem=0,
    maxmem=1,
    netin=0,
    netout=100,
    disk=0,
    maxdisk=1024,
)
CT = dict(type="lxc", node="n1", id="lxc/456", status="stopped")
STORE = dict(
    type="storage",
    node="n1",
    id="storage/n1/pool",
    status="available",
    storage="pool",
    disk=8,
    maxdisk=10,
)


async def test_sdk_snapshot(cluster):
    seen = []
    adapter = mock(
        cluster,
        [
            NODE,
            dict(VM, description="not returned"),
            CT,
            STORE,
            dict(VM, template=1),
            dict(type="network"),
        ],
        seen,
    )
    page = await adapter.inventory(0, 2)
    assert page.next_offset == 2
    assert [row.capabilities for row in page.devices] == [declared("proxmox")] * 2
    assert (await adapter.inventory(2, 2)).next_offset is None
    rows = await snapshot(adapter, {})
    assert seen == [1] and rows["health"] == dict(count=4, partial=0)
    assert "not returned" not in json.dumps(rows)
    assert scope(cluster)["provider"] == "proxmox"
    data = {rows[i]["kind"]: rows[i] for i in rows["inventory"]["ids"]}
    assert data["lxc"]["sample"] is None and data["lxc"]["status"] == "offline"
    assert data["storage"]["disk_bytes"] == 8
    assert data["qemu"]["disk_bytes"] is None
    assert data["node"]["sample"]["memory_percent"] == 50
    assert data["node"]["sample"]["cpu_percent"] == 0
    assert data["qemu"]["sample"]["memory_percent"] == 0
    assert data["qemu"]["sample"]["cpu_percent"] == 12.3
    assert data["qemu"]["sample"]["rx_bps"] is None
    assert data["qemu"]["parent"] == data["lxc"]["parent"] == data["node"]["identity"]["source_id"]


@pytest.mark.parametrize(
    "delta,uptime,expected", [(300, 1300, 80), (300, 10, None), (1000, 2000, None)]
)
async def test_counter_rates(cluster, delta, uptime, expected):
    first = mock(cluster, [VM])
    rows = await snapshot(first, {})
    sid = rows["inventory"]["ids"][0]
    second = mock(cluster, [dict(VM, netin=3000, netout=10, uptime=uptime)])
    await second.inventory(0, 100)
    second.at = first.at + timedelta(seconds=delta)
    r = await snapshot(second, {sid: dict(payload=rows[sid])})
    assert r[sid]["sample"]["rx_bps"] == expected
    assert r[sid]["sample"]["tx_bps"] is None


async def test_errors_are_safe(cluster):
    for status in (301, 401, 403, 500):

        def reject(req):
            return httpx.Response(
                status, text="private", headers={"location": "https://elsewhere.test"}
            )

        with pytest.raises(IntegrationError) as err:
            await Proxmox(cluster, httpx.MockTransport(reject)).inventory(0, 1)
        assert "private" not in str(err.value) and "test-token" not in str(err.value)
    for bad in ([], [VM, VM], [{"type": "node"}]):
        with pytest.raises(IntegrationError):
            await mock(cluster, bad).inventory(0, 1)
    cluster.token_file.chmod(0o644)
    with pytest.raises(IntegrationError):
        await mock(cluster, [VM]).inventory(0, 1)


def test_route_isolation(cluster, tmp_path, monkeypatch):
    path = tmp_path / "pve.json"
    path.write_text(json.dumps([cluster.model_dump(mode="json")]))
    assert bindings(path, uuid4()) == []
    for origin in ["http://example.org", "https://example.org/path", "https://x:y@example.org"]:
        with pytest.raises(ValueError):
            Cluster.model_validate(dict(cluster.model_dump(), origin=origin))
    monkeypatch.setattr(routes.settings, "TOD_PROXMOX_FILE", str(path))
    monkeypatch.setattr(routes, "configured", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        routes.proxmox, "configured", AsyncMock(side_effect=lambda t: bindings(path, t))
    )
    monkeypatch.setattr(routes.limiter, "enabled", False)
    monkeypatch.setattr(Proxmox, "_fetch", AsyncMock(return_value={str(uuid4()): NODE}))
    user = CurrentUser(uuid4(), cluster.tenant_id, "tenant_admin")
    old = app.dependency_overrides.copy()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    base = f"/api/tenants/{cluster.tenant_id}/integrations"
    try:
        c = TestClient(app)
        assert c.get(base).json()[0]["provider"] == "proxmox"
        r = c.get(f"{base}/{cluster.id}/inventory")
        assert r.status_code == 200 and "test-token" not in r.text and "pve.test" not in r.text
        assert c.get(f"{base}/{cluster.id}/clients").status_code == 404
        user.tenant_id = uuid4()
        assert c.get(base).status_code == 403
        assert (
            c.get(f"/api/tenants/{user.tenant_id}/integrations/{cluster.id}/monitor").status_code
            == 404
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


async def test_failed_poll_writes_only_health(cluster, monkeypatch):
    from unittest.mock import MagicMock
    from datetime import UTC, datetime
    from app.integrations import observations

    save = AsyncMock(return_value=1)
    monkeypatch.setattr(observations, "AsyncSessionLocal", MagicMock())
    monkeypatch.setattr(observations, "save", save)
    monkeypatch.setattr(observations, "read", AsyncMock(return_value=[]))
    monkeypatch.setattr(Proxmox, "_fetch", AsyncMock(side_effect=IntegrationError("Denied")))
    await observations.sync(cluster, datetime.now(UTC))
    assert save.await_count == 2
    assert save.await_args.args[1] == scope(cluster)
    assert save.await_args.args[-1] == {"health": {"error": "Denied"}}


async def test_missing_and_unknown_are_not_zero(cluster):
    adapter = mock(cluster, [dict(NODE, mem=None, cpu=None), dict(STORE, status="unknown")])
    rows = await snapshot(adapter, {})
    assert rows["health"]["partial"] == 2
    n, s = rows["inventory"]["ids"]
    assert rows[n]["sample"]["memory_percent"] is None
    assert rows[n]["sample"]["cpu_percent"] is None
    assert rows[s]["status"] == "unknown"


async def test_duplicate_ids_and_foreign_inventory_are_rejected(cluster, tmp_path):
    from app.integrations.native import NativeInventory

    path = tmp_path / "pve.json"
    path.write_text(json.dumps([cluster.model_dump(mode="json")] * 2))
    with pytest.raises(IntegrationError):
        bindings(path, None)
    page = await mock(cluster, [NODE]).inventory(0, 1)
    with pytest.raises(ValueError):
        await NativeInventory(AsyncMock(), uuid4()).candidates(page)


@pytest.mark.parametrize(
    "state,expected",
    [
        ("running", "resolve"),
        ("stopped", "fire"),
        ("paused", "fire"),
        ("suspended", "fire"),
        ("unknown", None),
        ("offline", None),
        (None, None),
    ],
)
def test_guest_policy(state, expected):
    assert routes.proxmox.transition(True, state) == expected
    assert routes.proxmox.transition(False, state) == "resolve"


def test_setup_permissions_and_preview(cluster, monkeypatch):
    monkeypatch.setattr(routes.limiter, "enabled", False)
    monkeypatch.setattr(routes.proxmox, "configured", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        routes,
        "pve_inventory",
        AsyncMock(
            return_value={
                "inventory": {"ids": ["a"]},
                "a": {
                    "name": "db",
                    "resource_id": "lxc/30",
                    "source_state": "running",
                    "private": "omit",
                },
            }
        ),
    )
    user = CurrentUser(uuid4(), cluster.tenant_id, "tenant_admin")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: AsyncMock())
    c = TestClient(app)
    base = f"/api/tenants/{cluster.tenant_id}/integrations/proxmox"
    data = {
        "label": "PVE",
        "origin": "https://cluster.test:8006",
        "token": "reader@pve!tod=private",
    }
    assert c.post(base + "/setup", json=data).status_code == 403
    assert c.post(base + f"/{cluster.id}/fleet").status_code == 403
    assert c.get(f"/api/tenants/{uuid4()}/integrations/proxmox/device/{uuid4()}").status_code == 403
    user = CurrentUser(uuid4(), None, "super_admin")
    response = c.post(base + "/setup", json=data)
    assert response.status_code == 200 and "private" not in response.text
    assert response.json()["resources"][0]["resource_id"] == "lxc/30"
    for invalid in (
        dict(origin="http://insecure"),
        dict(ca_pem="PRIVATE KEY"),
        dict(token="private"),
    ):
        response = c.post(base + "/setup", json=data | invalid)
        assert response.status_code == 422 and "private" not in response.text
    assert c.post(base + "/setup", json=data | dict(replace_id=str(cluster.id))).status_code == 409


async def test_guest_notification_channels(monkeypatch):
    from app.services import alert_evaluator as alerts

    tenant = str(uuid4())
    channels = [dict(tenant_id=tenant, channel_type=k) for k in ("email", "webhook", "slack")]
    channels.append(dict(tenant_id=str(uuid4()), channel_type="email"))
    lookup = AsyncMock(return_value=channels)
    dispatch = AsyncMock()
    monkeypatch.setattr(alerts, "_get_channels_for_tenant", lookup)
    monkeypatch.setattr(alerts, "_dispatch_async", dispatch)
    await routes.proxmox.notify_guests(tenant, [])
    lookup.assert_not_called()
    event = dict(status="firing")
    await routes.proxmox.notify_guests(tenant, [("vm", event)])
    dispatch.assert_awaited_once_with(event, channels[:2], "vm")


@pytest.mark.parametrize(
    "state,enabled,changed,expected",
    [
        ("stopped", True, True, "firing"),
        ("stopped", True, False, None),
        ("running", True, True, "resolved"),
        ("running", False, True, None),
        ("running", True, False, None),
        ("unknown", True, False, None),
    ],
)
async def test_guest_transition_delivery(monkeypatch, cluster, state, enabled, changed, expected):
    from types import SimpleNamespace
    from datetime import datetime, UTC
    from app.services import alert_evaluator as alerts

    link = SimpleNamespace(id=uuid4(), hostname="vm", proxmox_seen=None, proxmox_alerts=enabled)
    monkeypatch.setattr(routes.proxmox, "links", AsyncMock(return_value={"test": link}))
    monkeypatch.setattr(alerts, "_is_device_in_maintenance", AsyncMock(return_value=False))
    db = AsyncMock()
    now = datetime.now(UTC)
    db.scalar.return_value = now if changed else None
    events = await routes.proxmox.project(
        db, cluster, {"test": dict(kind="qemu", resource_id="qemu/1", source_state=state)}, now
    )
    if not expected:
        assert not events
    else:
        ((host, event),) = events
        assert host == "vm" and event["status"] == expected and event["value"] == state
        assert event["device_id"] == str(link.id)
        assert event["metric"] == "proxmox_guest_stopped"
