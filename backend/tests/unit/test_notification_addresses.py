import asyncio
import socket
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import settings
from app.services import notification_service as notifications


@pytest.mark.parametrize("addresses,expected", [([], "8.8.8.8"), (["10.20.0.8"], "10.20.0.8")])
async def test_webhook_connects_to_checked_ip_with_original_tls_name(
    monkeypatch, addresses, expected
):
    host = "receiver.example"
    origin = f"https://{host}:8443"
    entry = {"origin": origin, "addresses": addresses} if addresses else origin
    monkeypatch.setattr(settings, "NOTIFICATION_DESTINATIONS", {"tenant": [entry]})
    resolver = AsyncMock(
        return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 8443))
            for ip in ["10.20.0.8", "8.8.8.8"]
        ]
    )
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolver)
    seen = []

    def receive(request):
        seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        return httpx.Response(200)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(receive), **kw)
    )
    await notifications.send_test_notification(
        {"tenant_id": "tenant", "channel_type": "webhook", "webhook_url": origin + "/alerts"}
    )
    resolver.assert_awaited_once()
    assert seen == [(expected, f"{host}:8443", host)]


@pytest.mark.parametrize("kind", ["email", "slack", "webhook"])
async def test_unapproved_private_resolution_is_rejected_before_connect(monkeypatch, kind):
    host = "receiver.example"
    monkeypatch.setattr(
        settings, "NOTIFICATION_DESTINATIONS", {"tenant": [f"smtp://{host}", f"https://{host}"]}
    )
    monkeypatch.setattr(
        asyncio.get_running_loop(),
        "getaddrinfo",
        AsyncMock(
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.20.0.8", 443)),
            ]
        ),
    )
    channel = {
        "tenant_id": "tenant",
        "channel_type": kind,
        "smtp_host": host,
        "webhook_url": f"https://{host}/alerts",
        "slack_webhook_url": f"https://{host}/alerts",
    }
    with pytest.raises(ValueError, match="approved addresses"):
        await notifications.send_test_notification(channel)


@pytest.mark.parametrize("approved,pinned", [(False, False), (True, False), (True, True)])
async def test_smtp_channel_test_checks_and_pins_destination(monkeypatch, approved, pinned):
    from uuid import uuid4
    from fastapi import HTTPException
    from app.middleware.tenant_context import CurrentUser
    from app.routers import alerts
    from app.services import email_service

    tenant = uuid4()
    user = CurrentUser(uuid4(), tenant, "operator")
    host, ip = "mail.example", "10.20.0.8"
    entry = {"origin": f"smtp://{host}", "addresses": [ip] if pinned else []}
    monkeypatch.setattr(
        settings, "NOTIFICATION_DESTINATIONS", {str(tenant if approved else uuid4()): [entry]}
    )
    resolver = AsyncMock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 587))])
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolver)
    send = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(email_service, "send_test_email", send)
    data = alerts.SMTPTestRequest(smtp_host=host, to_address="ops@example.com")
    if pinned:
        await alerts.test_channel_smtp(tenant, data, user, None)
        send.assert_awaited_once()
        config = send.await_args.args[1]
        assert (config.host, config.port, config.delivery_address) == (host, 587, ip)
    else:
        with pytest.raises(HTTPException) as exc:
            await alerts.test_channel_smtp(tenant, data, user, None)
        assert exc.value.status_code == 400
        send.assert_not_awaited()
    assert resolver.await_count == int(approved)
