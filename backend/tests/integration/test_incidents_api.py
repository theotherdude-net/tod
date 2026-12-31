"""The incident list, page, timeline and actions over HTTP, as the people of two organizations."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.routers import incidents as routes

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def world(test_app, client, admin_session, auth_headers_factory, create_test_device):
    test_app.include_router(routes.router, prefix="/api")
    db, now = admin_session, datetime.now(UTC).replace(microsecond=0)
    start = now - timedelta(hours=2)
    w = dict(db=db, now=now, start=start, client=client)
    for who in ("mine", "other"):
        admin = await auth_headers_factory(db, role="tenant_admin")
        tenant = admin["tenant_id"]
        gate = await create_test_device(db, tenant, hostname="gate", ip_address="192.0.2.1")
        ap = await create_test_device(db, tenant, hostname="ap", ip_address="192.0.2.2")
        site = await db.scalar(
            text("INSERT INTO sites(tenant_id,name) VALUES(:t,'Tower') RETURNING id"),
            dict(t=tenant),
        )
        await db.execute(
            text("UPDATE devices SET site_id=:s,upstream_id=CASE WHEN id=:ap THEN CAST(:gate AS uuid) END WHERE tenant_id=:t"),
            dict(s=site, t=tenant, ap=ap.id, gate=gate.id),
        )  # fmt: skip
        w[who] = dict(
            admin=admin,
            tenant=tenant,
            gate=gate.id,
            ap=ap.id,
            root=f"/api/tenants/{tenant}/incidents",
        )
    mine = w["mine"]["tenant"]
    w["viewer"] = await auth_headers_factory(db, role="viewer", existing_tenant_id=mine)
    w["operator"] = await auth_headers_factory(db, role="operator", existing_tenant_id=mine)
    await db.commit()

    async def incident(who, state="open", begin=start, end=None, note=None):
        o = w[who]
        found = await db.scalar(
            text("""INSERT INTO incidents(tenant_id,opened_at,last_activity_at,closed_at,state,title,rule_version,signature)
                VALUES(:t,:at,:at,CASE WHEN :state='closed' THEN CAST(:at AS timestamptz) END,:state,'stored',2,ARRAY['device_offline'])
                RETURNING id"""),
            dict(t=o["tenant"], at=begin, state=state),
        )
        alerts = []
        for n, device in enumerate((o["ap"], o["gate"])):
            alert = await db.scalar(
                text("""INSERT INTO alert_events(device_id,tenant_id,status,severity,metric,fired_at,resolved_at)
                    VALUES(:d,:t,CAST(:s AS text),'critical','offline',:at,:end) RETURNING id"""),
                dict(d=device, t=o["tenant"], s="resolved" if end else "firing",
                     at=begin + timedelta(seconds=n * 30), end=end),
            )  # fmt: skip
            await db.execute(
                text("INSERT INTO incident_alerts(tenant_id,incident_id,alert_id,role,reason) VALUES(:t,:i,:a,'trigger','first')"),
                dict(t=o["tenant"], i=found, a=alert),
            )  # fmt: skip
            alerts.append(alert)
        if note:
            await db.execute(
                text("""INSERT INTO incident_notes(tenant_id,alert_id,author_id,body,resolution,share_evidence)
                    VALUES(:t,:a,:u,:b,true,:shared)"""),
                dict(t=o["tenant"], a=alerts[0], u=o["admin"]["user_id"], b=note, shared=note != "private"),
            )  # fmt: skip
        await db.commit()
        return found

    async def get(path, who="viewer", status=200):
        headers = (w[who] if who in ("viewer", "operator") else w[who]["admin"])["headers"]
        answer = await client.get(path, headers=headers)
        assert answer.status_code == status, answer.text
        return answer.json()

    w.update(incident=incident, get=get)
    yield w
    await db.rollback()


async def test_list_and_page_answer_in_words(world):
    w, db, mine = world, world["db"], world["mine"]
    now = await w["incident"]("mine")
    past = await w["incident"](
        "mine", "closed", w["start"] - timedelta(days=9), w["start"] - timedelta(days=9, hours=-1), "Replaced the cable"
    )  # fmt: skip
    await w["incident"](
        "mine",
        "closed",
        w["start"] - timedelta(days=8),
        w["start"] - timedelta(days=8, hours=-1),
        "private",
    )
    theirs = await w["incident"](
        "other", "closed", w["start"] - timedelta(days=9), w["start"], "Their fix"
    )
    await db.execute(
        text("""INSERT INTO audit_logs(tenant_id,user_id,device_id,action,details,created_at)
            VALUES(:t,:u,:d,'config_set','{"properties":{"password":"hunter2"}}',:at)"""),
        dict(
            t=mine["tenant"],
            u=w["operator"]["user_id"],
            d=mine["gate"],
            at=w["start"] - timedelta(hours=1),
        ),
    )
    await db.commit()

    (row,) = (await w["get"](mine["root"]))["items"]
    assert row["id"] == str(now)
    assert row["title"] == "gate went offline, with 1 device behind it"
    assert (row["devices"], row["firing"], row["waiting"], row["sites"]) == (2, 2, 2, ["Tower"])
    assert (row["severity"], row["ended_at"]) == ("critical", None)
    firing = await w["get"](f"/api/tenants/{mine['tenant']}/alerts?status=firing")
    assert [a["incident_id"] for a in firing["items"]] == [str(now)] * 2
    old = await w["get"](mine["root"] + "?state=past&limit=1")
    assert len(old["items"]) == 1 and old["more"]

    page = await w["get"](f"{mine['root']}/{now}")
    assert [m["hostname"] for m in page["members"]] == ["gate", "ap"]
    (said,) = page["said"]
    assert (said["what"], said["devices"], said["alerts"], said["hostname"]) == (
        "Stopped responding", 2, 2, None,
    )  # fmt: skip
    assert [c["title"] for c in page["changes"]] == ["Test User changed the configuration"]
    assert "hunter2" not in json.dumps(page)
    # Only a fix that was shared, and only from this organization.
    assert [(h["text"], h["incident_id"], h["same_device"]) for h in page["helped"]] == [
        ("Replaced the cable", str(past), True)
    ]
    # A verified fix can only be written on an alert that recovered.
    assert page["note_alert"] and page["fix_alert"] is None
    assert (await w["get"](f"{mine['root']}/{past}"))["fix_alert"]
    await w["get"](f"{mine['root']}/{theirs}", status=404)
    await w["get"](f"{w['other']['root']}", status=403)


async def test_timeline_keeps_what_matters_beside_a_flood_of_logs(world):
    w, db, mine = world, world["db"], world["mine"]
    found = await w["incident"]("mine")
    binding = await db.scalar(
        text("""INSERT INTO telemetry_bindings(tenant_id,device_id,collector,path,listener,protocol,address,enabled)
            VALUES(:t,:d,'main','local','incident-test','syslog','192.0.2.1',true) RETURNING id"""),
        dict(t=mine["tenant"], d=mine["gate"]),
    )
    await db.execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,binding_id,
                binding_revision,severity,program,message,source_address,collector)
            SELECT CAST(:at AS timestamptz)+n*interval '5 seconds',gen_random_uuid(),:t,:d,'syslog','bound',:b,1,
                CASE WHEN n%2=0 THEN 3 ELSE 6 END,'system',
                chr(65+n/52)||chr(65+(n/2)%26)||' failed','192.0.2.1','main'
            FROM generate_series(0,1200) n"""),
        dict(at=w["start"] - timedelta(minutes=10), t=mine["tenant"], d=mine["gate"], b=binding),
    )
    await db.commit()
    # RouterOS records who changed what as ordinary information, and that is what is looked for.
    for minutes, message in (
        (-14, "interface ether3 changed by winbox:sam (/interface set ether3 disabled=yes password=hunter2)"),
        (-13, "user sam logged in from 192.0.2.9 via winbox"),
        (-12, "ether3 link down"),
        (-200, "filter rule removed by sam"),
    ):  # fmt: skip
        await db.execute(
            text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,binding_id,
                    binding_revision,severity,program,message,source_address,collector)
                VALUES(:at,gen_random_uuid(),:t,:d,'syslog','bound',:b,1,6,'system,info',:m,'192.0.2.1','main')"""),
            dict(at=w["start"] + timedelta(minutes=minutes), t=mine["tenant"], d=mine["gate"], b=binding, m=message),
        )  # fmt: skip
    await db.commit()
    told = "interface ether3 changed by winbox:sam (/interface set ether3 disabled=yes"
    page = await w["get"](f"{mine['root']}/{found}")
    assert [c["title"].startswith(told) for c in page["changes"]] == [True]
    assert "hunter2" not in json.dumps(page)
    got = await w["get"](f"{mine['root']}/{found}/timeline")
    assert any(e["title"].startswith("system,info: " + told) for e in got["entries"])
    assert "system,info: ether3 link down" in [e["title"] for e in got["entries"]]
    assert "hunter2" not in json.dumps(got) and "logged in" not in json.dumps(got)
    kinds = [e["kind"] for e in got["entries"]]
    assert kinds.count("alert") == 2
    assert kinds.count("log") == 200
    assert {"kind": "log", "shown": 200, "total": None} in got["truncated"]
    assert got["entries"] == sorted(got["entries"], key=lambda e: e["at"])
    # Ordinary messages are left to the device's own log page.
    assert {e["severity"] for e in got["entries"] if e["kind"] == "log"} == {"warning", None}
    assert {d["hostname"] for d in got["devices"]} == {"gate", "ap"}
    await w["get"](f"{mine['root']}/{found}/timeline", "other", 403)


async def test_incidents_distinguish_router_actions_links_and_ordinary_text(world):
    w, db, mine = world, world["db"], world["mine"]
    found = await w["incident"]("mine")
    actions = [
        "added by sam",
        "port:changed by sam",
        "rule removed by sam",
        "rule moved by sam",
        "port disabled by sam",
        "port enabled by sam",
    ]
    links = ["link up", "port:link down."]
    other = [
        "Changed by sam",
        "unchanged by sam",
        "added by ",
        "moved by  sam",
        "blink down",
        "link uplink",
        "link DOWN",
        "link  up",
        "link down_more",
    ]
    records = [("syslog", 6, message) for message in actions + links + other]
    records += [
        ("syslog", 4, "urgent"),
        ("syslog", None, "ordinary"),
        ("trap", None, "unclassified"),
    ]
    bindings = {}
    for source in ("syslog", "trap"):
        bindings[source] = await db.scalar(
            text("""INSERT INTO telemetry_bindings(tenant_id,device_id,collector,path,listener,protocol,address,enabled)
                VALUES(:t,:d,'main','local','incident-test',:s,'192.0.2.1',true) RETURNING id"""),
            dict(t=mine["tenant"], d=mine["gate"], s=source),
        )
    await db.execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,device_id,source,match,binding_id,
                binding_revision,severity,message,source_address,collector)
            VALUES(:at,gen_random_uuid(),:t,:d,:s,'bound',:b,1,:level,:m,'192.0.2.1','main')"""),
        [
            dict(
                at=w["start"] + timedelta(seconds=i),
                t=mine["tenant"],
                d=mine["gate"],
                s=source,
                b=bindings[source],
                level=level,
                m=message,
            )
            for i, (source, level, message) in enumerate(records)
        ],
    )
    await db.commit()

    url = f"{mine['root']}/{found}"
    page = await w["get"](url)
    assert [change["title"] for change in page["changes"]] == actions[::-1]
    timeline = await w["get"](f"{url}/timeline")
    logs = [entry["title"] for entry in timeline["entries"] if entry["kind"] in ("log", "trap")]
    assert logs == actions + links + ["urgent", "unclassified"]


async def test_affected_devices_precede_their_shared_path_and_direct_children(world):
    w, db, mine = world, world["db"], world["mine"]
    found = await w["incident"]("mine")
    tenant = mine["tenant"]
    added = await db.scalars(
        text("""INSERT INTO devices(tenant_id,hostname,ip_address,status,api_port,api_ssl_port)
            SELECT :t,'hop-'||n,'198.51.100.'||n,'online',8728,8729 FROM generate_series(1,202) n
            RETURNING id"""),
        dict(t=tenant),
    )
    *path, child, grandchild = added
    # ap already points to gate. Both reach the same 200 upstream devices.
    links = [
        *zip([mine["gate"], *path[:-1]], path, strict=True),
        (child, mine["ap"]),
        (grandchild, child),
    ]
    await db.execute(
        text("UPDATE devices SET upstream_id=:parent WHERE tenant_id=:t AND id=:d"),
        [dict(t=tenant, d=d, parent=parent) for d, parent in links],
    )
    await db.execute(
        text("""INSERT INTO audit_logs(tenant_id,user_id,device_id,action,created_at)
            VALUES(:t,:u,:d,'config_set',:at)"""),
        [
            dict(t=tenant, u=w["operator"]["user_id"], d=d, at=w["start"])
            for d in (path[197], path[198], child, grandchild)
        ],
    )
    await db.commit()

    url = f"{mine['root']}/{found}"
    page = await w["get"](url)
    assert [row["hostname"] for row in page["members"]] == ["gate", "ap"]
    assert [row["device_id"] for row in page["changes"]] == [str(path[197])]
    timeline = await w["get"](f"{url}/timeline")
    assert timeline["devices_left_out"] == 3  # Two ancestors and the direct child.
    assert {row["id"] for row in timeline["devices"]} == {
        str(mine["ap"]),
        str(mine["gate"]),
        str(path[197]),
    }


async def test_a_loop_counts_each_alerting_device_once_and_preserves_first_alert_order(
    world, create_test_device
):
    db, mine = world["db"], world["mine"]
    found = await world["incident"]("mine")
    peer = await create_test_device(db, mine["tenant"], hostname="peer", ip_address="192.0.2.3")
    # ap -> gate -> peer -> gate. Both ap and gate reach only gate among the alerts.
    await db.execute(
        text("UPDATE devices SET upstream_id=:p WHERE tenant_id=:t AND id=:d"),
        [
            dict(t=mine["tenant"], d=d, p=p)
            for d, p in ((mine["gate"], peer.id), (peer.id, mine["gate"]))
        ],
    )
    await db.commit()

    page = await world["get"](f"{mine['root']}/{found}")
    assert [row["hostname"] for row in page["members"]] == ["ap", "gate"]
    assert page["title"] == "2 devices went offline"


async def test_an_operator_acknowledges_and_closes_and_a_viewer_does_not(world):
    w, db, mine = world, world["db"], world["mine"]
    found, theirs = await w["incident"]("mine"), await w["incident"]("other")

    async def act(who, action, incident=found):
        return await w["client"].post(
            f"{mine['root']}/{incident}/actions", json={"action": action}, headers=w[who]["headers"]
        )

    assert (await act("viewer", "close")).status_code == 403
    assert (await act("operator", "close", theirs)).status_code == 404
    assert (await act("operator", "erase")).status_code == 422
    assert (await act("operator", "acknowledge")).json() == {
        "action": "acknowledge", "changed": True, "count": 2,
    }  # fmt: skip
    assert (await act("operator", "acknowledge")).json()["changed"] is False
    assert (await w["get"](f"{mine['root']}/{found}"))["waiting"] == 0
    assert (await act("operator", "close")).json()["changed"] is True
    assert (await act("operator", "close")).json()["changed"] is False
    page = await w["get"](f"{mine['root']}/{found}")
    # Its alerts still fire: closing is a person's word, and the page says both.
    assert (page["state"], page["firing"]) == ("closed", 2)
    assert page["ended_at"] is not None
    await db.rollback()
    done = await db.execute(
        text("SELECT action,actor_id::text FROM incident_actions WHERE tenant_id=:t ORDER BY at"),
        dict(t=mine["tenant"]),
    )
    assert [tuple(r) for r in done] == [
        ("acknowledge", w["operator"]["user_id"]),
        ("close", w["operator"]["user_id"]),
    ]
    assert (
        await db.scalar(text("SELECT state FROM incidents WHERE id=:i"), dict(i=theirs)) == "open"
    )


async def test_overview_prioritizes_open_incidents_within_one_organization(world):
    w, db, mine = world, world["db"], world["mine"]

    async def overview(tenant):
        reply = await w["client"].post(
            "/api/fleet/workspace",
            params={"tenant_id": str(tenant)},
            json={"mode": "overview"},
            headers=w["viewer"]["headers"],
        )
        return reply

    await w["incident"]("other")
    assert (await overview(w["other"]["tenant"])).status_code == 403
    empty = await overview(mine["tenant"])
    assert empty.status_code == 200, empty.text
    assert empty.json()["attention"] == {"items": [], "total": 0, "backup": None}

    await w["incident"]("mine", "closed", w["start"], w["now"])
    warning = await w["incident"]("mine")
    single = await w["incident"]("mine", begin=w["start"] + timedelta(minutes=1))
    earlier = await w["incident"]("mine", begin=w["start"] + timedelta(minutes=2))
    later = await w["incident"]("mine", begin=w["start"] + timedelta(minutes=3))
    await db.execute(
        text("""UPDATE alert_events SET severity='warning'
            WHERE id IN (SELECT alert_id FROM incident_alerts WHERE incident_id=:i)"""),
        dict(i=warning),
    )
    await db.execute(
        text("""UPDATE alert_events SET metric='cpu_load', value=96, device_id=:gate
            WHERE id IN (SELECT alert_id FROM incident_alerts WHERE incident_id=:i)"""),
        dict(i=single, gate=mine["gate"]),
    )
    await db.execute(
        text("UPDATE devices SET backup_failed_at=now() WHERE id=:id"), dict(id=mine["gate"])
    )
    await db.commit()
    result = (await overview(mine["tenant"])).json()["attention"]
    assert result["total"] == 4
    assert result["backup"]["id"] == str(mine["gate"])
    rows = result["items"]
    assert [r["id"] for r in rows] == list(map(str, (earlier, later, single)))
    assert rows[0]["title"] == "gate went offline, with 1 device behind it"
    assert rows[0]["devices"] == rows[0]["firing"] == 2
    assert rows[0]["sites"] == ["Tower"]
    assert rows[2]["traffic_device"] == str(mine["gate"])
    assert rows[2]["title"] == "gate: processor load is high"
    assert rows[2]["clue"] == "Processor load reached 96%."
    await db.execute(
        text("""INSERT INTO config_backup_runs(tenant_id,device_id,commit_sha,trigger_type)
            VALUES(:t,:d,'saved','scheduled')"""),
        dict(t=mine["tenant"], d=mine["gate"]),
    )
    await db.commit()
    assert (await overview(mine["tenant"])).json()["attention"]["backup"] is None
