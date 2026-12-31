"""A certificate is retired only once its replacement is on the router."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import certificates


@pytest.fixture
def rotation(monkeypatch):
    old = SimpleNamespace(id=uuid4(), device_id=uuid4(), status="deployed")
    new = SimpleNamespace(id=uuid4())
    device = SimpleNamespace(
        hostname="edge", ip_address="192.0.2.1", ssh_port=22, tls_mode="portal_ca"
    )
    found = MagicMock()
    found.scalar_one_or_none.return_value = device
    db = AsyncMock()
    db.execute.return_value = found
    moves = []

    async def move(_db, cert_id, status):
        moves.append(("old" if cert_id == old.id else "new", status))

    for name, value in {
        "_get_tenant_id": uuid4(),
        "_get_cert_with_tenant_check": old,
        "get_ca_for_tenant": object(),
        "sign_device_cert": new,
        "get_cert_for_deploy": ("cert", "key", "ca"),
        "log_action": None,
    }.items():
        monkeypatch.setattr(certificates, name, AsyncMock(return_value=value))
    monkeypatch.setattr(certificates, "update_cert_status", move)

    async def rotate(reply):
        monkeypatch.setattr(certificates, "_deploy_cert_via_nats", AsyncMock(return_value=reply))
        user = SimpleNamespace(user_id=uuid4())
        return await certificates.rotate_cert.__wrapped__(None, old.id, None, user, user, db)

    return SimpleNamespace(rotate=rotate, moves=moves, old=old)


async def test_a_failed_renewal_keeps_the_certificate_in_use(rotation):
    result = await rotation.rotate({"success": False, "error": "unreachable"})
    assert not result.success and result.error == "unreachable"
    assert rotation.moves == [("new", "deploying"), ("new", "issued")]


async def test_a_renewal_retires_the_old_certificate_last(rotation):
    assert (await rotation.rotate({"success": True})).success
    assert rotation.moves == [("new", "deploying"), ("new", "deployed"), ("old", "superseded")]


async def test_only_a_certificate_in_use_can_be_renewed(rotation):
    rotation.old.status = "revoked"
    with pytest.raises(HTTPException) as refused:
        await rotation.rotate({"success": True})
    assert refused.value.status_code == 409 and rotation.moves == []
