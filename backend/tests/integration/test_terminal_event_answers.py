"""The log and trap answers the terminal's tests replay are the ones the API gives now."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.services import terminal_keys
from app.services.api_key_service import hash_key

from .test_telemetry_events_api import logs  # noqa: F401
from .test_tenant_isolation_audit import _bind_session_factory
from .test_terminal_check_answers import TIME, as_recorded

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
RECORDED = json.loads(
    (Path(__file__).parents[1] / "fixtures/terminal/events.json").read_text(encoding="utf-8")
)
# The instant the recorded answers were taken at. Every stored time is this, less whole seconds.
TAKEN = datetime(2026, 1, 5, 12, 0, 0, tzinfo=UTC)
CURSOR = re.compile(r"(\d+)\.([0-9a-f]{32})")
LINK_DOWN = dict(
    version="2c",
    trap_oid="1.3.6.1.6.3.1.1.5.3",
    varbind_count=2,
    varbinds=[
        ["1.3.6.1.2.1.2.2.1.8.7", "integer", "2"],
        ["1.3.6.1.2.1.31.1.1.1.1.7", "string", "ether7"],
    ],
)
VENDOR = dict(
    version="2c",
    trap_oid="1.3.6.1.4.1.14988.1.1.99.0.7",
    varbind_count=1,
    varbinds=[["1.3.6.1.4.1.14988.1.1.99.1", "string", "x"]],
)


async def test_the_recorded_event_answers_are_what_the_api_says_now(
    logs,  # noqa: F811
    admin_engine,
    monkeypatch,
):
    _bind_session_factory(monkeypatch, terminal_keys, admin_engine)
    s, ids = logs, RECORDED["ids"]
    db, owner, other = s["db"], s["owner"], s["other"]
    tenant, device, second = owner["tenant_id"], str(s["device"].id), str(s["second"].id)
    names = {tenant: ids["tenant"], device: ids["device"], second: ids["second"]}
    trap = dict(source="trap", severity=None, facility=None, program=None)
    for n, (age, row) in enumerate(
        (
            (60, dict(message="login failure for user admin from 192.0.2.17 via ssh",
                      severity=3, facility=4, program="system,error,critical")),
            (120, dict(message="linkDown", attributes=json.dumps(LINK_DOWN), **trap)),
            (180, dict(message="ether7 link down", program="interface,info", dev=s["second"])),
            # What a device wrote is stored as it came. Cleaning it is the reader's work.
            (240, dict(message="note \x1b[31mred\x1b[0m \x07bell", severity=5, time_text="jan/05 11:55:59")),
            (300, dict(message="Unknown trap", attributes=json.dumps(VENDOR), match="vpn", **trap)),
        )
    ):  # fmt: skip
        await s["add"](age=age, id=uuid.UUID(ids["events"][n]), **row)
    # The other organization's device has the same address. None of its lines may appear below.
    await s["add"]("theirs on the shared address", tenant=other, dev=s["theirs"])
    token = terminal_keys.PREFIX + uuid.uuid4().hex
    await db.execute(
        text("""INSERT INTO terminal_keys(id,tenant_id,user_id,name,fingerprint,token_hash)
            VALUES(:id,:t,:u,'fixture',:fp,:hash)"""),
        dict(id=uuid.uuid4(), t=tenant, u=s["viewer"]["user_id"], fp=uuid.uuid4().hex,
             hash=hash_key(token)),
    )  # fmt: skip
    await db.commit()
    terminal = dict(headers={"Authorization": "Bearer " + token})
    ahead = s["now"] - TAKEN
    shift = ahead // timedelta(microseconds=1)

    async def said(who, tenant=None, **params):
        """One answer with this run's ids and times set to the file's, and the raw reply."""
        reply = await s["get"](who, tenant=tenant, **params)
        asked, raw = datetime.now(UTC), reply.json()
        body = as_recorded(raw, names, ahead)
        if "as_of" in body:
            # The one time that is the server's own clock: checked for sense and for how it
            # is written, then set to the instant the file was taken at.
            at = raw["as_of"]
            assert TIME.fullmatch(at), at
            assert abs(asked - datetime.fromisoformat(at)) < timedelta(seconds=30), at
            fixed = TAKEN.isoformat().replace("+00:00", "Z" if at.endswith("Z") else "+00:00")
            assert re.sub(r"\.\d+", "", re.sub(r"\d", "0", at)) == re.sub(r"\d", "0", fixed), at
            body["as_of"] = fixed
            # With no older row left, the answer says it looked back a day from where it
            # began, which is the server's clock again.
            began = datetime.fromisoformat(params.get("to") or at) - timedelta(days=1)
            if datetime.fromisoformat(raw["searched_to"]) == began:
                body["searched_to"] = (TAKEN - timedelta(days=1)).isoformat()
        if body.get("next"):
            # A cursor is a receipt time in microseconds and an event id. The time moves too.
            micros, event = CURSOR.fullmatch(raw["next"]).groups()
            body["next"] = f"{int(micros) - shift}.{event}"
        return dict(status=reply.status_code, body=body), raw

    try:
        got = {}
        # The terminal asks for 50 a page. Three a page here makes the file hold two pages.
        got["list"], first = await said(terminal, limit=3)
        got["older"], _ = await said(terminal, limit=3, cursor=first["next"], to=first["as_of"])
        got["device"], _ = await said(terminal, device_id=second)
        got["search"], _ = await said(terminal, text="LINK DOWN")
        got["other_organizations_device"], _ = await said(terminal, device_id=str(s["theirs"].id))
        got["missing_scope"], _ = await said(await s["key"]("devices:read"))
        got["other_organization"], _ = await said(terminal, tenant=other["tenant_id"])
        await db.execute(text("DELETE FROM terminal_keys WHERE tenant_id=:t"), dict(t=tenant))
        await db.commit()
        got["revoked"], _ = await said(terminal)
    finally:
        await db.execute(text("DELETE FROM terminal_keys WHERE tenant_id=:t"), dict(t=tenant))
        await db.commit()
    assert got == RECORDED["cases"], "ANSWERS " + json.dumps(got, sort_keys=True)
