"""Public-origin readiness is an explicit, bounded installation operation."""

import asyncio
import json
import ssl
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import https_check
from app.middleware.tenant_context import CurrentUser, get_current_user
from app.routers import system_health

URL = "https://tod.example.org"
ROUTE = "/api/system-health/https"
OK = {"status": "ok", "version": "fixture"}


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(system_health.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(uuid4(), None, "super_admin")
    monkeypatch.setattr(system_health.settings, "APP_BASE_URL", URL)
    monkeypatch.setattr(system_health.settings, "APP_VERSION", "fixture")
    return TestClient(app)


class Peer:
    def __init__(self, status=200, payload=OK, raw=None):
        data = json.dumps(payload).encode()
        self.reply = (
            raw
            or (
                f"HTTP/1.1 {status} Response\r\nContent-Length: {len(data)}\r\n"
                "Location: https://elsewhere.example.org/\r\nContent-Type: application/json\r\n\r\n"
            ).encode()
            + data
        )
        self.request = b""
        self.closed = False

    async def connect(self, host, port, *, ssl, server_hostname, **kwargs):
        assert (host, port, server_hostname) == ("tod.example.org", 443, "tod.example.org")
        assert ssl.check_hostname and ssl.verify_mode == 2
        reader = asyncio.StreamReader()
        reader.feed_data(self.reply)
        reader.feed_eof()
        return reader, self

    def write(self, data):
        self.request += data

    async def drain(self):
        return None

    def get_extra_info(self, name):
        assert name == "peercert"
        return {"notAfter": "Dec 12 07:00:00 2029 GMT"}

    def close(self):
        self.closed = True


def stub(monkeypatch, peer):
    dial = AsyncMock(side_effect=peer.connect)
    monkeypatch.setattr(asyncio, "open_connection", dial)
    return dial


def test_only_manual_test_dials_with_no_credentials_or_redirects(client, monkeypatch):
    peer = Peer()
    dial = stub(monkeypatch, peer)
    status = client.get(ROUTE)
    assert status.headers["cache-control"] == "no-store"
    assert status.json() == {"url": URL}
    assert client.get(ROUTE + "/test").status_code == 405
    for kwargs in [
        {"json": {"url": "https://elsewhere.example.org"}},
        {"params": {"url": "https://elsewhere.example.org"}},
    ]:
        assert client.post(ROUTE + "/test", **kwargs).status_code == 400
    dial.assert_not_called()
    response = client.post(
        ROUTE + "/test", headers={"Authorization": "Bearer fixture", "Cookie": "a=private"}
    )
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "url": URL,
        "status": "ready",
        "expires": "2029-12-12T07:00:00+00:00",
    }
    dial.assert_awaited_once()
    assert peer.closed and peer.request.split(b"\r\n") == [
        b"GET /api/health HTTP/1.0",
        b"Host: tod.example.org",
        b"Connection: close",
        b"",
        b"",
    ]


@pytest.mark.parametrize("role", ["tenant_admin", "operator", "viewer", "api_key"])
def test_only_super_admin_can_read_or_start(client, monkeypatch, role):
    client.app.dependency_overrides[get_current_user] = lambda: CurrentUser(uuid4(), uuid4(), role)
    dial = stub(monkeypatch, Peer())
    assert client.get(ROUTE).status_code == 403
    assert client.post(ROUTE + "/test").status_code == 403
    dial.assert_not_called()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "http://tod.example.org",
        "https://localhost",
        "https://192.0.2.10",
        "https://[::1]",
        "https://admin:fixture@tod.example.org",
        URL + "?test",
        URL + "#fragment",
        URL + "/admin",
        URL + ":8443",
        URL + "//",
        URL + "\n",
        "https://*.example.org",
        "https://" + ("t" * 64) + ".example.org",
    ],
)
def test_only_the_configured_https_dns_origin(client, monkeypatch, value):
    monkeypatch.setattr(system_health.settings, "APP_BASE_URL", value)
    dial = stub(monkeypatch, Peer())
    assert client.get(ROUTE).json() == {"url": None}
    assert client.post(ROUTE + "/test").json() == {
        "url": None,
        "status": "unconfigured",
        "expires": None,
    }
    dial.assert_not_called()


@pytest.mark.parametrize(
    "status,payload",
    [
        (302, OK),
        (500, OK),
        (200, ["fixture"]),
        (200, {"status": "ok"}),
        (200, {"status": "ok", "version": "different"}),
        (200, {"detail": "private marker"}),
        (200, {"status": "ok", "version": "fixture", "extra": "x" * 17000}),
    ],
)
def test_only_a_matching_health_response_is_ready(client, monkeypatch, status, payload):
    peer = Peer(status, payload)
    dial = stub(monkeypatch, peer)
    result = client.post(ROUTE + "/test")
    dial.assert_awaited_once()
    assert peer.closed and result.json()["status"] == "unexpected"
    assert "private marker" not in result.text


@pytest.mark.parametrize(
    "failure,result",
    [
        (ssl.SSLCertVerificationError("private marker"), "certificate"),
        (OSError("private marker"), "unreachable"),
        (TimeoutError(), "timeout"),
    ],
)
def test_local_errors_only(client, monkeypatch, failure, result):
    monkeypatch.setattr(asyncio, "open_connection", AsyncMock(side_effect=failure))
    assert client.post(ROUTE + "/test").json() == {"url": URL, "status": result, "expires": None}


@pytest.mark.asyncio
async def test_total_deadline_and_one_active_test(monkeypatch):
    entered = asyncio.Event()

    async def wait(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(https_check, "TIMEOUT", 0.2)
    monkeypatch.setattr(asyncio, "open_connection", wait)
    active = asyncio.create_task(https_check.test_url(URL))
    await asyncio.wait_for(entered.wait(), 1)
    try:
        assert (await https_check.test_url(URL))["status"] == "busy"
    finally:
        assert (await active)["status"] == "timeout"
    peer = Peer()
    stub(monkeypatch, peer)
    assert (await https_check.test_url("https://TOD.example.org/"))["status"] == "ready"
