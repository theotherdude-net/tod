"""The answers the terminal's tests replay are the ones the API gives now, denials included."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services import terminal_keys
from app.services.api_key_service import hash_key

from .test_checks_api import api  # noqa: F401
from .test_tenant_isolation_audit import _bind_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
RECORDED = json.loads(
    (Path(__file__).parents[1] / "fixtures/terminal/checks.json").read_text(encoding="utf-8")
)
# The instant the recorded answers were taken at. Every stored time is this, less whole seconds.
TAKEN = datetime(2026, 1, 5, 12, 0, 0, 250000, tzinfo=UTC)
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)")
RESULT = text("""INSERT INTO check_results(at,tenant_id,check_id,vantage_id,state,latency_ms)
    VALUES(:at,:t,:c,:v,:state,:ms)""")


def as_recorded(value, names, ahead):
    """This run's ids become the file's, and its times move back to when the file was taken."""
    if isinstance(value, dict):
        return {k: as_recorded(v, names, ahead) for k, v in value.items()}
    if isinstance(value, list):
        return [as_recorded(v, names, ahead) for v in value]
    if not isinstance(value, str):
        return value
    if TIME.fullmatch(value):
        moved = (datetime.fromisoformat(value) - ahead).isoformat()
        if value.endswith("Z"):
            # Some routes write UTC as Z and some as +00:00. The file keeps each as it came.
            moved = moved.removesuffix("+00:00") + "Z"
        # Moving a time must not hide a change in how the API writes one.
        assert re.sub(r"\d", "0", moved) == re.sub(r"\d", "0", value), value
        return moved
    return names.get(value, value)


async def test_the_recorded_check_answers_are_what_the_api_says_now(
    api, client, admin_engine, create_test_device, monkeypatch  # noqa: F811
):  # fmt: skip
    _bind_session_factory(monkeypatch, terminal_keys, admin_engine)
    db, owner, other, ids = api["db"], api["owner"], api["other"], RECORDED["ids"]
    tenant, device, mine = (
        owner["tenant_id"],
        str(api["device"].id),
        str(api["agents"]["mine"]),
    )
    second = str((await create_test_device(db, tenant, ip_address="192.0.2.22")).id)
    # The route looks for the device in its own session, so it must be committed first.
    await db.commit()
    names = {
        tenant: ids["tenant"],
        device: ids["device"],
        second: ids["second"],
        mine: ids["agent"],
    }
    made = {}
    for body in (
        dict(agents=[mine], min_vantages=2, device_id=device),
        dict(name="off", enabled=False, device_id=device),
        dict(name="quiet", device_id=second),
        dict(name="dns name", kind="dns", target="svc.example.net", device_id=device,
             options=dict(server="192.0.2.53", record="AAAA")),
        dict(name="web port", kind="tcp", target="192.0.2.80", port=443),
    ):  # fmt: skip
        reply = await api["make"](**body)
        assert reply.status_code == 201, reply.text
        made[reply.json()["name"]] = reply.json()["id"]
        names[reply.json()["id"]] = ids["checks"][reply.json()["name"]]
    # The other organization has a check on its own device. None of it may appear below.
    theirs = await api["call"](
        "POST", who=other, tenant=other["tenant_id"],
        json=dict(name="theirs", kind="ping", target="192.0.2.1", device_id=str(api["theirs"].id)),
    )  # fmt: skip
    assert theirs.status_code == 201, theirs.text
    now = datetime.now(UTC).replace(microsecond=250000) - timedelta(seconds=1)
    await db.execute(
        text("UPDATE checks SET created_at=:at,updated_at=:at WHERE tenant_id=:t"),
        dict(at=now - timedelta(days=1), t=tenant),
    )
    for check, place, age, state, ms in (
        ("gateway", None, 5, "fail", 12.5),
        ("gateway", None, 65, "fail", 12.5),
        ("gateway", None, 125, "ok", 12.5),
        ("gateway", mine, 5, "ok", 31.0),
        ("gateway", mine, 65, "fail", None),
        ("off", None, 5, "fail", 12.5),
        ("dns name", None, 5, "ok", 2.25),
        ("web port", None, 5, "error", None),
    ):
        row = dict(at=now - timedelta(seconds=age), t=tenant, c=made[check], v=place)
        await db.execute(RESULT, dict(row, state=state, ms=ms))
    token = terminal_keys.PREFIX + uuid.uuid4().hex
    viewer = api["viewer"]
    await db.execute(
        text("""INSERT INTO terminal_keys(id,tenant_id,user_id,name,fingerprint,token_hash)
            VALUES(:id,:t,:u,'fixture',:fp,:hash)"""),
        dict(id=uuid.uuid4(), t=tenant, u=viewer["user_id"], fp=uuid.uuid4().hex,
             hash=hash_key(token)),
    )  # fmt: skip
    await db.commit()
    terminal = dict(headers={"Authorization": "Bearer " + token})

    async def said(who, tenant=None):
        reply = await api["call"]("GET", who=who, tenant=tenant)
        return dict(status=reply.status_code, body=as_recorded(reply.json(), names, now - TAKEN))

    try:
        got = dict(
            list=await said(terminal),
            missing_scope=await said(await api["key"]("devices:read")),
            other_organization=await said(terminal, other["tenant_id"]),
        )
        # The terminal's key reads. It never makes, changes, removes or runs a check.
        check = f"/{made['gateway']}"
        for method, path in (
            ("POST", ""),
            ("PUT", check),
            ("DELETE", check),
            ("POST", check + "/run"),
        ):
            refused = await api["call"](method, path, who=terminal, json={})
            assert refused.status_code in (401, 404, 405), (method, path, refused.text)
            assert refused.status_code != 404 or path.endswith("/run")
        await db.execute(text("DELETE FROM terminal_keys WHERE tenant_id=:t"), dict(t=tenant))
        await db.commit()
        got["revoked"] = await said(terminal)
    finally:
        await db.execute(text("DELETE FROM terminal_keys WHERE tenant_id=:t"), dict(t=tenant))
        await db.commit()
    assert got == RECORDED["cases"], json.dumps(got, indent=1, sort_keys=True)
