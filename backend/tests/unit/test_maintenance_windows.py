"""Unit tests for maintenance window model, router schemas, and alert suppression.

Tests cover:
- MaintenanceWindow ORM model imports and field definitions
- MaintenanceWindowCreate/Update/Response Pydantic schema validation
- Alert evaluator _is_device_in_maintenance integration
- Router registration in main app
"""

from datetime import datetime, timezone, timedelta

import pytest


class TestMaintenanceWindowModel:
    """Test that the MaintenanceWindow ORM model is importable and has correct fields."""

    def test_model_importable(self):
        from app.models.maintenance_window import MaintenanceWindow

        assert MaintenanceWindow.__tablename__ == "maintenance_windows"

    def test_model_exported_from_init(self):
        from app.models import MaintenanceWindow

        assert MaintenanceWindow.__tablename__ == "maintenance_windows"

    def test_model_has_required_columns(self):
        from app.models.maintenance_window import MaintenanceWindow

        mapper = MaintenanceWindow.__mapper__
        column_names = {c.key for c in mapper.columns}
        expected = {
            "id",
            "tenant_id",
            "name",
            "device_ids",
            "start_at",
            "end_at",
            "suppress_alerts",
            "notes",
            "created_by",
            "created_at",
            "updated_at",
        }
        assert expected.issubset(column_names), f"Missing columns: {expected - column_names}"


class TestMaintenanceWindowSchemas:
    """Test Pydantic schemas for request/response validation."""

    def test_create_schema_valid(self):
        from app.routers.maintenance_windows import MaintenanceWindowCreate

        data = MaintenanceWindowCreate(
            name="Nightly update",
            device_ids=["abc-123"],
            start_at=datetime.now(timezone.utc),
            end_at=datetime.now(timezone.utc) + timedelta(hours=2),
            suppress_alerts=True,
            notes="Scheduled maintenance",
        )
        assert data.name == "Nightly update"
        assert data.suppress_alerts is True

    def test_create_schema_defaults(self):
        from app.routers.maintenance_windows import MaintenanceWindowCreate

        data = MaintenanceWindowCreate(
            name="Quick reboot",
            device_ids=[],
            start_at=datetime.now(timezone.utc),
            end_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        assert data.suppress_alerts is True  # default
        assert data.notes is None

    def test_update_schema_partial(self):
        from app.routers.maintenance_windows import MaintenanceWindowUpdate

        data = MaintenanceWindowUpdate(name="Updated name")
        assert data.name == "Updated name"
        assert data.device_ids is None  # all optional

    def test_response_schema(self):
        from app.routers.maintenance_windows import MaintenanceWindowResponse

        data = MaintenanceWindowResponse(
            id="abc",
            tenant_id="def",
            name="Test",
            device_ids=["x"],
            start_at=datetime.now(timezone.utc).isoformat(),
            end_at=datetime.now(timezone.utc).isoformat(),
            suppress_alerts=True,
            notes=None,
            created_by="ghi",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        assert data.id == "abc"


class TestRouterRegistration:
    """Test that the maintenance_windows router is properly registered."""

    def test_router_importable(self):
        from app.routers.maintenance_windows import router

        assert router is not None

    def test_router_has_routes(self):
        from app.routers.maintenance_windows import router

        paths = [r.path for r in router.routes]
        assert any("maintenance-windows" in p for p in paths)

    def test_main_app_includes_router(self):
        try:
            from app.main import app
        except ImportError:
            pytest.skip("app.main requires full dependencies (prometheus, etc.)")
        # Read the paths off the OpenAPI schema rather than app.routes: since
        # FastAPI 0.141 an included router is a _IncludedRouter with no .path,
        # so introspecting app.routes raises AttributeError. The schema is the
        # public surface and is what this test actually cares about.
        route_paths_str = " ".join(app.openapi()["paths"])
        assert "maintenance-windows" in route_paths_str


class TestAlertEvaluatorMaintenance:
    """Test that alert_evaluator has maintenance window check capability."""

    @pytest.mark.asyncio
    async def test_muted_event_keeps_history_without_delivery(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock
        from app.services import alert_evaluator as ev
        from app.services import notification_service as notifications

        session = AsyncMock()
        session.execute.return_value = MagicMock()
        session.execute.return_value.fetchone.return_value = ("id", None, None)
        factory = MagicMock()
        factory.return_value.__aenter__.return_value = session
        monkeypatch.setattr(ev, "AdminAsyncSessionLocal", factory)
        monkeypatch.setattr(ev, "_is_device_in_maintenance", AsyncMock(return_value=True))
        monkeypatch.setattr(ev, "publish_event", AsyncMock())
        monkeypatch.setattr(notifications, "dispatch_notifications", AsyncMock())
        for status in ("firing", "resolved"):
            event = await ev._create_alert_event(
                "d", "t", None, status, "critical", "offline", None, None, None
            )
            await ev._dispatch_async(event, [{}], "device")
        assert session.commit.await_count == 2
        notifications.dispatch_notifications.assert_not_awaited()
        ev.publish_event.assert_not_awaited()
        for metric in (ev.CERTIFICATE_CHANGED_METRIC, ev.SSH_KEY_METRIC):
            event = await ev._create_alert_event(
                "d", "t", None, "firing", "critical", metric, None, None, None
            )
            assert not event.get("muted")
        assert ev.publish_event.await_count == 2


@pytest.mark.asyncio
async def test_delivery_records_only_successful_channels(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import notification_service as service

    monkeypatch.setattr(service, "_send_email", AsyncMock())
    monkeypatch.setattr(service, "_send_webhook", AsyncMock(side_effect=TimeoutError))
    channels = [{"id": "ok", "channel_type": "email"}, {"id": "failed", "channel_type": "webhook"}]
    assert await service.dispatch_notifications({}, channels, "device") == {"ok"}


@pytest.mark.asyncio
async def test_deferred_routing(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import maintenance_delivery as delivery

    channels = [{"channel_type": "email"}, {"channel_type": "slack"}]
    ev = delivery.evaluator
    monkeypatch.setattr(ev, "_get_channels_for_tenant", AsyncMock(return_value=channels))
    monkeypatch.setattr(ev, "_get_channels_for_rule", AsyncMock(return_value=[]))
    monkeypatch.setattr(ev, "_vpn_parent_firing", AsyncMock(return_value=True))
    row = dict(tenant_id="t", device_id="d", metric="offline", rule_id="r", enabled=True)
    assert await delivery._channels(row) == []
    ev._vpn_parent_firing.return_value = False
    assert await delivery._channels(row) == channels
    row["enabled"] = False
    assert await delivery._channels(row) == []
    row.update(enabled=True, metric="cpu")
    assert await delivery._channels(row) == []
    row.update(metric="proxmox_guest_stopped", rule_id=None, proxmox_alerts=True)
    assert await delivery._channels(row) == channels[:1]
    row["proxmox_alerts"] = False
    assert await delivery._channels(row) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status,expected", [("firing", "failed"), ("resolved", "accepted")])
async def test_delayed_retry_and_recovery_use_distinct_channels(monkeypatch, status, expected):
    from unittest.mock import AsyncMock, MagicMock
    from uuid import uuid4
    from app.services import maintenance_delivery as worker

    channels = [dict(id=str(uuid4()), name=n) for n in ("failed", "accepted")]
    row = dict(id=uuid4(), status=status, maintenance_sent=[channels[1]["id"]], hostname="test")
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.mappings.return_value.first.return_value = row
    factory = MagicMock()
    factory.begin.return_value.__aenter__.return_value = db
    monkeypatch.setattr(worker, "AdminAsyncSessionLocal", factory)
    monkeypatch.setattr(worker, "_channels", AsyncMock(return_value=channels))
    monkeypatch.setattr(worker, "_event", lambda row: {})
    dispatch = AsyncMock(return_value=set())
    monkeypatch.setattr(worker, "dispatch_notifications", dispatch)
    assert await worker.process_one()
    assert [c["name"] for c in dispatch.await_args.args[1]] == [expected]
    assert db.execute.await_args.args[1]["retry"] == (status == "firing")
