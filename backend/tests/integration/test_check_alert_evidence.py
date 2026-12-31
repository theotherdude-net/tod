"""A check's alert as evidence: what the history says about it, and to whom."""

import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import set_tenant_context
from app.middleware.tenant_context import CurrentUser
from app.routers import events

from .test_check_alerts import watch  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NAME, TARGET = "probe-zq7-fixture", "203.0.113.77"


async def test_check_alert_evidence_rks(
    watch,  # noqa: F811
    app_engine,
    create_test_device,
    create_test_user,
    monkeypatch,
):
    s, a, b = watch, watch["a"], watch["b"]
    db = s["db"]

    async def sealed(plaintext, tenant_id):
        return "sealed:" + plaintext

    monkeypatch.setattr("app.services.crypto.encrypt_data_transit", sealed)
    # Two sites, a device at each, and a check on each that names its device.
    site, device, check = {}, dict(north=a["device"]), {}
    device["south"] = (await create_test_device(db, a["tenant"], ip_address="192.0.2.31")).id
    for name, from_server in (("north", True), ("south", False)):
        site[name] = await db.scalar(
            text("INSERT INTO sites(tenant_id,name) VALUES(:t,:name) RETURNING id"),
            dict(t=a["tenant"], name=name),
        )
        await db.execute(
            text("UPDATE devices SET site_id=:s WHERE id=:d"), dict(s=site[name], d=device[name])
        )
        check[name] = a[name] = await db.scalar(
            text("""INSERT INTO checks(tenant_id,name,kind,target,from_server,agents,device_id,
                    failing_after,min_vantages)
                VALUES(:t,:name,'ping',:target,:server,:agents,:device,2,1) RETURNING id"""),
            dict(
                t=a["tenant"],
                name=f"{NAME} {name}",
                target=TARGET,
                server=from_server,
                agents=[] if from_server else [a["agent"]],
                device=device[name],
            ),
        )
    person = (await create_test_user(db, a["tenant"], role="viewer")).id
    stranger = (await create_test_user(db, b["tenant"])).id
    await db.commit()
    await s["said"]("a", "server", "north", "fail", "fail")
    await s["said"]("a", "agent", "south", "fail", "fail")
    fired = dict(
        (
            await db.execute(
                text("SELECT device_id,id FROM alert_events WHERE tenant_id=:t"),
                dict(t=a["tenant"]),
            )
        ).all()
    )
    await db.rollback()
    alert = {name: fired[device[name]] for name in ("north", "south")}

    async def ask(call, *args, user):
        async with AsyncSession(app_engine, expire_on_commit=False) as session:
            await set_tenant_context(session, str(user.tenant_id))
            result = await call(*args, user, session)
            await session.commit()
            return result

    def grant(where, tenant=a["tenant"], user=person):
        scopes = ["msp:evidence", f"site:{where}"]
        return CurrentUser(user, tenant, "api_key", scopes, api_key_id=uuid4())

    member = CurrentUser(person, a["tenant"], "viewer")
    whole = await ask(events.evidence, a["tenant"], 50, 0, None, None, user=member)
    # Stamped with when it fired, and linked to the alert, its device and the check by ID.
    stamps = dict(
        (
            await db.execute(
                text("SELECT id,fired_at FROM alert_events WHERE tenant_id=:t"),
                dict(t=a["tenant"]),
            )
        ).all()
    )
    await db.rollback()
    assert sorted(
        ({k: v for k, v in i.items() if k != "hostname"} for i in whole["items"]),
        key=lambda i: str(i["id"]),
    ) == sorted(
        [
            dict(
                id=alert[name],
                device_id=device[name],
                at=stamps[alert[name]],
                kind="alert",
                facts=dict(severity="warning", metric=f"check:{check[name]}"),
            )
            for name in ("north", "south")
        ],
        key=lambda i: str(i["id"]),
    )
    # Nothing the operator typed or the target said travels with it: no name, target or message.
    said = json.dumps(whole, default=str)
    assert NAME not in said and TARGET not in said and "failing" not in said

    # A site's grant reads its own site's alert and nothing of the other site's.
    for where, about, found in (
        ("north", "north", 1),
        ("south", "south", 1),
        ("north", "south", 0),
        ("south", "north", 0),
    ):
        record = await ask(
            events.site_record, a["tenant"], site[where], alert[about], user=grant(site[where])
        )
        assert [i["id"] for i in record["items"]] == [alert[about]] * found, (where, about)
        assert NAME not in json.dumps(record, default=str)
    # Access is decided on each read: a grant for one site is not one for the other, a key
    # without the grant is refused, and another organization reads none of it.
    for user, where in (
        (grant(site["north"]), site["south"]),
        (CurrentUser(person, a["tenant"], "api_key", ["msp:evidence"]), site["north"]),
        (member, site["north"]),
        (grant(site["north"], b["tenant"], stranger), site["north"]),
    ):
        with pytest.raises(HTTPException) as refused:
            await ask(events.site_record, a["tenant"], where, alert["north"], user=user)
        assert refused.value.status_code == 403
    theirs = CurrentUser(stranger, b["tenant"], "tenant_admin")
    with pytest.raises(HTTPException) as refused:
        await ask(events.evidence, a["tenant"], 50, 0, None, None, user=theirs)
    assert refused.value.status_code == 403
    assert (await ask(events.evidence, b["tenant"], 50, 0, None, None, user=theirs))["items"] == []

    # Recovery is a second entry for the same alert. A deleted device takes its entries along.
    await s["said"]("a", "server", "north", "ok")
    await db.execute(text("DELETE FROM checks WHERE id=:c"), dict(c=check["south"]))
    await db.execute(text("DELETE FROM devices WHERE id=:d"), dict(d=device["south"]))
    await db.commit()
    after = await ask(events.evidence, a["tenant"], 50, 0, None, None, user=member)
    assert {i["device_id"] for i in after["items"]} == {device["north"]}
    assert ("recovered", alert["north"]) in {(i["kind"], i["id"]) for i in after["items"]}
    assert all(set(i["facts"]) <= {"severity", "metric"} for i in after["items"])
    record = await ask(
        events.site_record, a["tenant"], site["south"], alert["south"], user=grant(site["south"])
    )
    assert record["items"] == []
