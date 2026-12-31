import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.integrations.features import declared
from app.integrations.native import NativeInventory
from app.integrations.sdk import InventoryProvider
from app.integrations.unifi import Binding, IntegrationError, UniFi, bindings
from app.main import app
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers import integrations as routes


@pytest.fixture
def binding(tmp_path):
    file = tmp_path / "test.key"
    file.write_text("fixture-only\n")
    return Binding(
        tenant_id=uuid4(),
        id=uuid4(),
        site_id=uuid4(),
        label="North",
        origin="https://console.example.test:8443",
        key_file=file,
    )


def device(tenant_id, kind="snmp"):
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        site_id=None,
        device_type=kind,
        hostname="Known router",
        ip_address="192.0.2.8",
        status="online",
        model=None,
        firmware_version="1",
        routeros_version=None,
        encrypted_credentials="must-not-serialize",
    )


def test_bindings(binding, tmp_path):
    file = tmp_path / "sites.json"
    assert bindings("", binding.tenant_id) == []
    file.write_text(json.dumps([binding.model_dump(mode="json")]))
    assert bindings(str(file), binding.tenant_id) == [binding]
    assert bindings(str(file), uuid4()) == []
    dupe = binding.model_copy(update={"tenant_id": uuid4(), "id": uuid4()})
    file.write_text(json.dumps([b.model_dump(mode="json") for b in [binding, dupe]]))
    with pytest.raises(IntegrationError):
        bindings(str(file), binding.tenant_id)


@pytest.mark.parametrize(
    "origin",
    ["http://controller.test", "https://controller.test/path", "https://a:b@controller.test"],
)
def test_origin_is_a_bare_https_origin(binding, origin):
    with pytest.raises(ValueError):
        Binding(**{**binding.model_dump(), "origin": origin})


async def test_contract_and_reconciliation(binding):
    source = uuid4()

    def handler(request):
        assert request.method == "GET"
        assert request.headers["X-API-Key"] == "fixture-only"
        assert request.url.path == f"/proxy/network/integration/v1/sites/{binding.site_id}/devices"
        assert dict(request.url.params) == {"offset": "0", "limit": "25"}
        return httpx.Response(
            200,
            json={
                "offset": 0,
                "totalCount": 8,
                "data": [
                    {
                        "id": str(source),
                        "name": "North AP",
                        "ipAddress": "192.0.2.8",
                        "state": "UPDATING",
                        "extra": "private",
                    }
                ],
            },
        )

    external: InventoryProvider = UniFi(binding, transport=httpx.MockTransport(handler))
    page = await external.inventory(0, 25)
    assert page.devices[0].capabilities == declared("unifi")
    assert page.devices[0].status == "unknown" and page.devices[0].identity.source_id == str(source)
    assert "private" not in page.model_dump_json() and page.next_offset == 1
    db = AsyncMock()
    db.scalar.return_value = 2
    db.scalars.return_value = [device(binding.tenant_id, kind) for kind in ("routeros", "snmp")]
    native = NativeInventory(db, binding.tenant_id)
    local: InventoryProvider = native
    inventory = await local.inventory(0, 25)
    assert [d.capabilities for d in inventory.devices] == [declared("routeros"), declared("snmp")]
    assert inventory.total == 2 and "must-not-serialize" not in inventory.model_dump_json()
    matches = await native.candidates(page)
    assert [d.identity.provider for d in matches["192.0.2.8"]] == ["routeros", "snmp"]
    with pytest.raises(ValueError):
        await NativeInventory(db, uuid4()).candidates(page)


async def test_statistics(binding):
    uid = uuid4()

    def handler(request):
        assert request.url.path.endswith(f"/devices/{uid}/statistics/latest")
        return httpx.Response(
            200,
            json={
                "cpuUtilizationPct": 0,
                "uptimeSec": 600,
                "uplink": {"rxRateBps": 32},
                "lastHeartbeatAt": "2026-10-10T10:10:00Z",
            },
        )

    sample = await UniFi(binding, transport=httpx.MockTransport(handler)).latest(str(uid))
    assert sample.cpu_percent == 0 and sample.rx_bps == 32
    assert sample.memory_percent is None and sample.tx_bps is None
    assert sample.last_heartbeat.year == 2026


@pytest.mark.parametrize("status", [200, 302, 401, 403, 429, 503])
async def test_controller_errors_are_sanitized(binding, status):
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(
            status,
            headers={"Location": "https://other.example.test"},
            text="untrusted controller response",
        )

    with pytest.raises(IntegrationError) as error:
        await UniFi(binding, transport=httpx.MockTransport(handler)).inventory(0, 10)
    assert seen == ["console.example.test"]
    assert "untrusted" not in str(error.value) and "fixture-only" not in str(error.value)


def test_routes(binding, monkeypatch, tmp_path):
    path = tmp_path / "bindings.json"
    path.write_text(json.dumps([binding.model_dump(mode="json")]))
    monkeypatch.setattr(routes.settings, "TOD_INTEGRATIONS_FILE", str(path))
    monkeypatch.setattr(routes.limiter, "enabled", False)
    overrides = app.dependency_overrides.copy()
    user = CurrentUser(uuid4(), binding.tenant_id, "tenant_admin")
    db = AsyncMock()
    db.scalars.return_value = [device(binding.tenant_id)]
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    remote_id = uuid4()
    upstream = AsyncMock(
        return_value={
            "offset": 0,
            "totalCount": 1,
            "data": [{"id": str(remote_id), "state": "ONLINE", "ipAddress": "192.0.2.8"}],
        }
    )
    monkeypatch.setattr(UniFi, "_get", upstream)
    base = f"/api/tenants/{binding.tenant_id}/integrations"
    try:
        client = TestClient(app)
        monkeypatch.setattr(routes, "configured", AsyncMock(return_value=[binding]))
        monkeypatch.setattr(routes.proxmox, "configured", AsyncMock(return_value=[]))
        payload = {"console_id": "test-console", "api_key": "test-secret"}
        setup = base + "/unifi/setup"
        assert client.post(setup, json=payload).status_code == 403
        user.role = "super_admin"
        from app.integrations.unifi import Site

        lookup = AsyncMock(return_value=[Site(id=remote_id, name="Demo")])
        monkeypatch.setattr(routes, "list_sites", lookup)
        response = client.post(setup, json=payload)
        assert response.status_code == 200 and "test-secret" not in response.text
        assert "test-secret" not in lookup.call_args.args[0].model_dump_json()
        assert client.post(setup, json={**payload, "site_id": str(uuid4())}).status_code == 400
        user.role = "tenant_admin"
        result = client.get(base)
        assert result.status_code == 200 and set(result.json()[0]) == {
            "id",
            "label",
            "site_id",
            "provider",
            "managed",
            "local",
        }
        preview = base + f"/{binding.id}/inventory"
        assert client.get(base + f"/{uuid4()}/inventory").status_code == 404
        assert client.get(preview + "?limit=150").status_code == 422
        for role in ["viewer", "operator", "api_key"]:
            user.role = role
            assert client.get(preview).status_code == 403
        user.role = "tenant_admin"
        assert client.get(preview.replace(str(binding.tenant_id), str(uuid4()))).status_code == 403
        upstream.assert_not_awaited()
        res = client.get(preview)
        assert res.status_code == 200 and res.json()["devices"][0]["status"] == "online"
        assert len(res.json()["candidates"]["192.0.2.8"]) == 1
        upstream.return_value = {"uptimeSec": 123}
        assert (
            client.get(base + f"/{binding.id}/devices/{remote_id}/latest").json()["uptime_seconds"]
            == 123
        )
        upstream.side_effect = IntegrationError("Unavailable")
        assert client.get(preview).status_code == 502
        db.add.assert_not_called()
        db.commit.assert_not_awaited()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(overrides)


async def test_setup_lists_only_site_names_and_ids(binding):
    from app.integrations.unifi import list_sites

    ids = [uuid4(), uuid4()]

    def serve(request):
        assert request.url.path == "/proxy/network/integration/v1/sites"
        offset = int(request.url.params["offset"])
        return httpx.Response(
            200,
            json={
                "offset": offset,
                "totalCount": 2,
                "data": [{"id": str(ids[offset]), "name": "North", "internalReference": "ignored"}],
            },
        )

    sites = await list_sites(binding, transport=httpx.MockTransport(serve))
    assert [s.id for s in sites] == ids
    assert all(set(s.model_dump()) == {"id", "name"} for s in sites)


async def test_unifi_monitor(binding):
    from app.integrations.observations import collect

    child, parent = map(str, [uuid4(), uuid4()])

    def serve(request):
        path = request.url.path
        assert request.method == "GET"
        if path.endswith("/clients"):
            data = dict(
                offset=0,
                totalCount=1,
                data=[dict(id=child, name="Phone", type="WIRELESS", secret="ignore")],
            )
        elif path.endswith("/devices"):
            data = dict(
                offset=0,
                totalCount=2,
                data=[dict(id=child, state="ONLINE"), dict(id=parent, state="OFFLINE")],
            )
        elif path.endswith("/latest"):
            data = dict(interfaces=dict(radios=[{"frequencyGHz": 5, "txRetriesPct": 0}]))
        else:
            assert path.endswith(child)
            data = dict(
                id=child,
                uplink=dict(deviceId=parent),
                interfaces=dict(
                    ports=[dict(idx=5, state="DOWN", maxSpeedMbps=10000, secret="hidden")],
                    radios=[dict(frequencyGHz=5, channel=149, channelWidthMHz=80)],
                ),
            )
        return httpx.Response(200, json=data)

    adapter = UniFi(binding, transport=httpx.MockTransport(serve))
    rows = await collect(adapter)
    assert rows[child]["parent"] == parent
    interfaces = rows[child]["interfaces"]
    assert interfaces["ports"][0]["maxSpeedMbps"] == 10000
    assert "secret" not in interfaces["ports"][0]
    assert interfaces["radios"][0]["channel"] == 149
    assert rows[child]["sample"]["radios"][0]["txRetriesPct"] == 0
    assert rows[parent]["sample"] is None
    assert "secret" not in (await adapter.clients(0, 25)).model_dump_json()
    adapter.latest = AsyncMock(side_effect=IntegrationError("Missing"))
    assert (await collect(adapter))[child]["gaps"] == ["statistics"]


async def test_no_partial_inventory(binding):
    from app.integrations.observations import collect

    remote = str(uuid4())

    def serve(request):
        return httpx.Response(
            200,
            json={
                "offset": int(request.url.params["offset"]),
                "totalCount": 2,
                "data": [{"id": remote}],
            },
        )

    with pytest.raises(IntegrationError, match="changed"):
        await collect(UniFi(binding, transport=httpx.MockTransport(serve)))


def test_agent_results(monkeypatch):
    monkeypatch.setattr(routes.limiter, "enabled", False)
    from app.routers import remote_checks as check
    from datetime import UTC, datetime
    import hashlib

    token = uuid4().hex
    a = check.Agent(
        tenant_id=uuid4(),
        site_id=uuid4(),
        id=uuid4(),
        digest=hashlib.sha256(token.encode()).hexdigest(),
        checks=["dns"],
        label="North",
    )
    monkeypatch.setattr(check, "load_agents", lambda: [a])
    mock = AsyncMock()
    monkeypatch.setattr(check, "save", mock)
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    try:
        client = TestClient(app)
        url = f"/api/remote-checks/{a.id}"
        headers = {"Authorization": "Agent " + token}
        row = dict(
            name="dns",
            state="WARNING",
            at=datetime.now(UTC).isoformat(),
            output="slow",
            perfdata="dns=1s",
        )
        assert client.post(url, json=[row]).status_code == 401
        assert client.post(url, json=[dict(row, name="other")], headers=headers).status_code == 422
        assert (
            client.post(url, json=[dict(row, tenant_id=str(uuid4()))], headers=headers).status_code
            == 422
        )
        mock.assert_not_awaited()
        assert client.post(url, json=[row], headers=headers).json() == {"received": 1}
        assert mock.await_args.args[1]["tenant"] == a.tenant_id
        monkeypatch.setattr(check, "load_agents", lambda: [])
        assert client.post(url, json=[row], headers=headers).status_code == 401
    finally:
        app.dependency_overrides.pop(get_db)


async def test_explicit_connector(binding):
    from app.integrations.unifi import Console, list_sites

    file = binding.key_file
    file.write_text("other: ignored\nexample: fixture\n")
    options = dict(key_file=file, key_label="example", console_id="ABC:123")
    with pytest.raises(ValueError):
        Console(origin=binding.origin, **options)
    with pytest.raises(ValueError):
        Console(origin="https://api.ui.com", key_file=file)
    console = Console(origin="https://api.ui.com", **options)

    def serve(request):
        assert request.headers["X-API-Key"] == "fixture"
        assert request.url.host == "api.ui.com"
        assert (
            request.url.path == "/v1/connector/consoles/ABC:123/proxy/network/integration/v1/sites"
        )
        return httpx.Response(200, json=dict(offset=0, totalCount=0, data=[]))

    assert await list_sites(console, transport=httpx.MockTransport(serve)) == []
    file.write_text("example: a\nexample: b\n")
    with pytest.raises(IntegrationError):
        await list_sites(console, transport=httpx.MockTransport(serve))


async def test_sync_keeps_claim_slot_separate_from_measurement_time(binding, monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import MagicMock
    from app.integrations import observations as obs

    slot = datetime(2026, 1, 1, tzinfo=UTC)
    store = AsyncMock(return_value=1)
    collect = AsyncMock(return_value={"inventory": {"ids": []}})
    monkeypatch.setattr(obs, "AsyncSessionLocal", MagicMock())
    monkeypatch.setattr(obs, "save", store)
    monkeypatch.setattr(obs, "collect", collect)
    start = datetime.now(UTC)
    await obs.sync(binding, slot)
    claim, sample = store.await_args_list
    assert claim.args[2:] == (slot, {"claim": {}})
    assert start <= sample.args[2] <= datetime.now(UTC)
    store.return_value = 0
    await obs.sync(binding, slot)
    collect.assert_awaited_once()


async def test_clients_count_every_page_without_storing_client_names():
    from app.integrations.observations import client_counts
    from app.integrations.unifi import ClientPage

    ap = uuid4()
    pages = [
        ClientPage(
            offset=i,
            totalCount=3,
            data=[dict(id=uuid4(), type=kind, uplinkDeviceId=ap, name="private")],
        )
        for i, kind in enumerate(["WIRELESS", "WIRED", "WIRELESS"])
    ]
    adapter = SimpleNamespace(clients=AsyncMock(side_effect=pages))
    assert await client_counts(adapter) == dict(total=3, wired=1, wireless=2, counts={str(ap): 2})
    adapter.clients = AsyncMock(side_effect=[pages[0], pages[0]])
    with pytest.raises(IntegrationError):
        await client_counts(adapter)


async def test_controller_only_projection_is_opt_in(binding):
    from datetime import UTC, datetime
    from app.integrations.observations import reconcile

    source, target = uuid4(), uuid4()
    binding = binding.model_copy(update={"snmp_links": {source: target}})
    db = AsyncMock()
    db.scalar.return_value = target
    at = datetime.now(UTC)
    row = {"status": "online", "sample": {"cpu_percent": 0, "memory_percent": 62.8}}
    await reconcile(db, binding, {str(source): row}, at)
    assert db.execute.await_count == 1  # Alert resolution only.
    db.reset_mock()
    binding = binding.model_copy(update={"project_status": True})
    await reconcile(db, binding, {str(source): row}, at)
    sql, params = db.execute.await_args_list[0].args
    for field in (
        "encrypted_credentials",
        "encrypted_credentials_transit",
        "credential_profile_id",
    ):
        assert f"{field} IS NULL" in str(sql)
    assert params["tenant"] == binding.tenant_id and params["device"] == target
    assert params["at"] == at and params["online"]
    assert params["cpu"] == 0 and params["memory"] == 63
    db.reset_mock()
    await reconcile(db, binding, {str(source): {"status": "unknown"}}, at)
    db.execute.assert_not_awaited()


@pytest.mark.parametrize("address", ["127.0.0.1", "8.8.8.8", "169.254.0.1", "example.org", "::1"])
def test_port_setup_requires_lan(address):
    from app.integrations.ports import PortSetup

    with pytest.raises(ValueError):
        PortSetup(source_id=uuid4(), address=address, community="fixture")


async def test_port_discovery_works_without_controller_ports(binding, monkeypatch):
    from app.integrations import ports
    from app.services.interface_discovery import selection, classify
    from fastapi import HTTPException
    from types import SimpleNamespace

    data = ports.PortSetup(source_id=uuid4(), address="192.168.1.1", community="fixture")
    assert "fixture" not in repr(data)
    adapter = AsyncMock()
    adapter.binding = binding
    item = SimpleNamespace(identity=SimpleNamespace(source_id=str(data.source_id)), model="U7 Lite")
    adapter.inventory.return_value = SimpleNamespace(total=1, devices=[item], next_offset=None)
    db = AsyncMock()
    rows = [dict(name="eth0", unique=True, selectable=True)]
    monkeypatch.setattr(ports, "discover", AsyncMock(return_value=rows))
    assert (await ports.preview(db, adapter, data))[1] == rows
    adapter.details.assert_not_awaited()
    assert selection(rows, {"eth0": " WAN "}) == ({"eth0": 0}, {"eth0": "WAN"})
    with pytest.raises(HTTPException, match="Rediscover"):
        selection(rows, {"stale": ""})
    assert classify("wifi1ap3", 6) == "Wireless"
    assert classify("br0", 6) == "Bridge"
    assert classify("ether1", 6) == "Ethernet"
    assert classify("eth1.22", 6) == "VLAN"
    assert classify("sfp-sfpplus1", 6) == "SFP"
    item.model = "UDR7"
    rows.extend(dict(name=f"eth{i}", unique=True, selectable=True) for i in range(1, 5))
    adapter.details.return_value = (None, {"ports": [{"idx": i + 1} for i in range(5)]})
    assert (await ports.preview(db, adapter, data))[1][3]["port"] == 4


async def test_link_selection_rechecks_site_membership(binding, monkeypatch):
    from fastapi import HTTPException
    from pydantic import SecretStr
    from types import SimpleNamespace

    request = SimpleNamespace()
    selection = routes.LinkSelection(source_ids=[uuid4()])
    adapter = UniFi(binding)
    db = AsyncMock()
    call = routes.link_devices.__wrapped__
    with pytest.raises(HTTPException, match="managed on the server"):
        await call(request, binding.tenant_id, selection, None, adapter, db)
    binding._encrypted_key = SecretStr("fixture")
    monkeypatch.setattr(routes, "inventory_devices", AsyncMock(return_value=[]))
    with pytest.raises(HTTPException, match="selected device"):
        await call(request, binding.tenant_id, selection, None, adapter, db)
    db.add.assert_not_called()


async def test_unifi_teleport_without_ids_preserves_paging_and_ap_counts(binding):
    from app.integrations.observations import client_counts

    ap = uuid4()
    pages = {
        0: [{"type": "TELEPORT"}, {"type": "TELEPORT", "id": None}],
        2: [{"id": str(uuid4()), "type": "WIRELESS", "uplinkDeviceId": str(ap)}],
    }

    def serve(request):
        offset = int(request.url.params["offset"])
        return httpx.Response(200, json=dict(offset=offset, totalCount=3, data=pages[offset]))

    adapter = UniFi(binding, transport=httpx.MockTransport(serve))
    assert await client_counts(adapter) == dict(total=3, wireless=1, wired=0, counts={str(ap): 1})
    for kind in ("WIRELESS", "WIRED"):
        pages[0] = [{"type": kind}]
        with pytest.raises(IntegrationError, match="Invalid connected client page"):
            await client_counts(adapter)


async def test_verify_counts_complete_traffic_including_zero(binding, monkeypatch):
    from app.integrations import verify

    samples = [{"rx_bps": 0, "tx_bps": 0}, {"rx_bps": 1}, {}, None]
    rows = {
        str(i): dict(status="online", sample=sample, parent=None)
        for i, sample in enumerate(samples)
    }
    rows["inventory"] = {"ids": list(rows)}
    rows["health"] = {"partial": 1}
    monkeypatch.setattr(
        verify, "list_sites", AsyncMock(return_value=[SimpleNamespace(id=binding.site_id)])
    )
    monkeypatch.setattr(verify, "collect", AsyncMock(return_value=rows))
    monkeypatch.setattr(
        verify, "client_counts", AsyncMock(return_value=dict(total=0, wired=0, wireless=0))
    )
    result = await verify.verify(binding)
    assert result["statistics"] == 3
    assert result["traffic"] == 1
    assert result["partial"] == 1


async def test_local_switch_requires_same_site_and_all_links(binding, monkeypatch):
    from fastapi import HTTPException
    from pydantic import SecretStr
    from app.integrations.unifi import Console, Site

    device_id = uuid4()
    current = binding.model_copy(update={"snmp_links": {device_id: uuid4()}})
    current._encrypted_key = SecretStr("old")
    target = Console(origin="https://192.168.1.1", key_file="/dev/null")
    target._setup_key = SecretStr("new")
    target._tls_name = "console.test"
    target._pem = "public-pem"
    inventory = AsyncMock(return_value=[])
    monkeypatch.setattr(routes, "inventory_devices", inventory)
    with pytest.raises(HTTPException, match="original site"):
        await routes.check_links(target, current, [Site(id=uuid4(), name="Other")])
    inventory.assert_not_called()
    sites = [Site(id=binding.site_id, name="Office")]
    with pytest.raises(HTTPException, match="missing linked devices"):
        await routes.check_links(target, current, sites)
    inventory.return_value = [
        SimpleNamespace(identity=SimpleNamespace(source_id=str(device_id)), name="Office AP")
    ]
    assert await routes.check_links(target, current, sites) == ["Office AP"]
    candidate = inventory.call_args.args[0].binding
    assert candidate.id == binding.id and candidate.tenant_id == binding.tenant_id
    assert candidate._encrypted_key is None and candidate._setup_key == target._setup_key
    assert candidate._pem == target._pem and candidate._tls_name == target._tls_name


async def test_local_transport_uses_tls_name_without_changing_target(binding, monkeypatch):
    from pydantic import SecretStr
    from app.integrations.unifi import list_sites
    from app.services import crypto

    saved = binding.model_copy(update={"origin": "https://192.168.1.1/"})
    saved._tls_name = "console.test"
    saved._encrypted_key = SecretStr("ciphertext")
    decrypt = AsyncMock(return_value="local-only")
    monkeypatch.setattr(crypto, "decrypt_credentials_transit", decrypt)

    def serve(request):
        assert request.url.host == "192.168.1.1"
        assert request.headers["Host"] == request.extensions["sni_hostname"] == "console.test"
        assert request.headers["X-API-Key"] == "local-only"
        assert request.url.path == "/proxy/network/integration/v1/sites"
        return httpx.Response(200, json=dict(offset=0, totalCount=0, data=[]))

    assert await list_sites(saved, transport=httpx.MockTransport(serve)) == []
    decrypt.assert_awaited_once_with("ciphertext", str(saved.tenant_id))
    saved._pem = "invalid"
    with pytest.raises(IntegrationError, match="public UniFi"):
        await list_sites(saved, transport=httpx.MockTransport(serve))


async def test_local_setup_rejects_mixed_credentials_and_foreign_site(monkeypatch):
    from fastapi import HTTPException

    for args in [
        dict(local_ip="127.0.0.1"),
        dict(local_ip="192.168.1.1", console_id="cloud"),
        dict(console_id="cloud", tls_name="wrong"),
    ]:
        with pytest.raises(HTTPException) as exc:
            await routes.connect_unifi(uuid4(), routes.UniFiSetup(api_key="test", **args), None)
        assert exc.value.status_code == 422
    monkeypatch.setattr(routes, "configured", AsyncMock(return_value=[]))
    with pytest.raises(HTTPException, match="original managed site"):
        await routes.connect_unifi(
            uuid4(), routes.UniFiSetup(api_key="test", console_id="cloud", replace_id=uuid4()), None
        )
    with pytest.raises(HTTPException, match="public CA"):
        routes.public_pem("-----BEGIN PRIVATE KEY-----")
