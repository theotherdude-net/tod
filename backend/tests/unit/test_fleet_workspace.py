from app.routers.metrics import attach_uplinks


def test_only_current_same_source_links_and_explicit_routes_win():
    def device(uid, kind="snmp", parent=None):
        return dict(id=uid, device_type=kind, upstream_id=parent)

    def obs(uid, site="a", integration="main", parent="gateway"):
        return dict(
            device=uid, subject=uid, site_id=site, integration_id=integration, parent=parent
        )

    rows = [
        device("gateway"),
        device("ap"),
        device("other"),
        device("second"),
        device("routed", parent="router"),
        device("router", "routeros"),
    ]
    attach_uplinks(
        rows,
        [
            obs("gateway"),
            obs("ap"),
            obs("other", "b"),
            obs("second", integration="elsewhere"),
            obs("routed"),
            obs("router"),
            obs("missing"),
        ],
    )
    assert [r["upstream_id"] for r in rows] == [None, "gateway", None, None, "router", None]
    assert rows[1]["relationship"] == "UniFi uplink"
    assert "unifi_linked" not in rows[-1]


def test_bounded_fleet_pages_and_isolation():
    from uuid import UUID
    from app.services.fleet_workspace import Workspace, workspace

    def uid(i):
        return UUID(int=i + 1)

    rows = [
        dict(
            id=uid(i),
            hostname=f"router-{i}",
            tenant_id=1,
            tenant_name="Fleet",
            site_name=f"Site {i % 10}",
            model=None,
            ip_address="",
            device_type="routeros",
            unifi_linked=False,
            status="offline" if i == 812 else "online",
            upstream_id=uid(0) if 0 < i < 800 else None,
        )
        for i in range(1000)
    ]
    rows[-1].update(tenant_id=2, upstream_id=uid(0))

    def view(mode="devices", **options):
        return workspace(rows, Workspace(mode=mode, **options))

    result = view()
    assert result["directory"]["items"][0]["id"] == uid(812)
    assert len(result["directory"]["items"]) == 15
    assert view(page=999)["directory"]["items"][-1]["id"] == uid(999)
    assert view(focus=uid(999))["parent"] is None
    assert view(issues=True)["matches"] == 1
    assert view(status="offline", group="MikroTik", site="Site 2")["matches"] == 1
    assert view(status="online", issues=True)["matches"] == 0
    assert view(site="Site 9")["matches"] == 100
    assert view(term="ROUTER-999")["matches"] == 1
    assert view(group="SNMP")["matches"] == 0
    tree = view("network", focus=uid(799))["branches"]
    assert len(tree["items"]) == 6
    branch = next(b for b in tree["items"] if b["root"]["id"] == uid(0))
    assert branch["related"]["total"] == 799
    assert branch["related"]["items"][-1]["id"] == uid(799)
    child = view("network", term="router-777")["branches"]["items"][0]
    assert child["root"]["id"] == uid(0) and child["related"]["total"] == 1
    assert len(view("overview")["items"]) == 25
    assert view("overview", term="router-999")["items"][-1]["id"] == uid(999)


def test_overview_tracks_contact_and_scopes_incident_branch():
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4
    from app.services.fleet_workspace import Workspace, workspace

    now = datetime.now(UTC)

    def row(name, parent=None):
        return dict(
            id=uuid4(),
            hostname=name,
            tenant_id=1,
            site_name=None,
            device_type="snmp",
            unifi_linked=True,
            status="online",
            upstream_id=parent,
            last_seen=now,
        )

    root = row("gateway")
    kids = [row(f"radio-{n}", root["id"]) for n in range(10)]
    kids[0]["last_seen"] = now - timedelta(minutes=12)
    kids[1]["last_seen"] = None
    rows = [root, *kids]
    result = workspace(rows, Workspace(mode="overview", incident=kids[-1]["id"]))
    assert result["issues"] == result["stale"] == 2
    assert result["current"]["id"] == kids[-1]["id"]
    assert result["parent"]["id"] == result["items"][0]["id"] == root["id"]
    assert result["related"]["page"] == 1
    assert len(result["related"]["items"]) == 5
    assert workspace(rows, Workspace(mode="devices", freshness=15, issues=True))["matches"] == 1
    assert result["downstream_issues"] == 2
    missing = workspace(rows, Workspace(mode="overview", incident=uuid4()))
    assert missing["missing"] and missing["current"] is None and missing["items"] == []


def test_maintenance_does_not_turn_offline_or_stale_devices_online():
    from uuid import uuid4
    from app.services.fleet_workspace import Workspace, workspace

    root = uuid4()
    rows = [
        dict(
            id=root,
            hostname="gateway",
            site_name=None,
            tenant_id=1,
            device_type="snmp",
            unifi_linked=False,
            status="online",
            upstream_id=None,
        )
    ]
    for status in ("offline", "online"):
        rows.append(
            dict(
                rows[0],
                id=uuid4(),
                upstream_id=root,
                status=status,
                last_seen=None,
                in_maintenance=True,
            )
        )
    result = workspace(rows, Workspace(mode="overview", incident=root))
    assert result["online"] == result["groups"]["SNMP"]["online"] == 1
    assert result["maintenance"] == 2
    assert result["issues"] == result["stale"] == result["downstream_online"] == 0
