import pytest
from pydantic import ValidationError

from app.schemas.device import DeviceUpdate


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"polling_profile": "inherit"},
        {"polling_profile": "balanced"},
        {"polling_profile": "real-time"},
        {"polling_profile": "low-bandwidth"},
        {"polling_profile": "custom", "polling_seconds": 10},
        {"polling_profile": "custom", "polling_seconds": 300},
        {"poll_boost": False},
    ],
)
def test_profile_patch_keeps_unrelated_fields_absent(payload):
    assert DeviceUpdate(**payload).model_dump(exclude_unset=True) == payload


@pytest.mark.parametrize(
    "payload",
    [
        {"polling_profile": "unknown"},
        {"polling_profile": "custom"},
        {"polling_seconds": 20},
        {"polling_profile": "balanced", "polling_seconds": 30},
        {"polling_profile": "custom", "polling_seconds": 9},
        {"polling_profile": "custom", "polling_seconds": 301},
        {"polling_profile": "custom", "polling_seconds": 20.5},
    ],
)
def test_invalid_profile_patch(payload):
    with pytest.raises(ValidationError):
        DeviceUpdate(**payload)


@pytest.mark.parametrize("kind", ["routeros", "snmp"])
async def test_operator_override_and_cancel(kind, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import AsyncMock, MagicMock
    from uuid import uuid4

    from app.models.device import Device
    from app.services import device as service

    device = Device(id=uuid4(), tenant_id=uuid4(), device_type=kind)
    result = MagicMock()
    result.scalar_one_or_none.return_value = result.scalar_one.return_value = device
    db = AsyncMock()
    db.execute.return_value = result
    monkeypatch.setattr(service, "_build_device_response", lambda row: row)

    async def update(**fields):
        await service.update_device(db, device.tenant_id, device.id, DeviceUpdate(**fields), b"")

    before = datetime.now(timezone.utc)
    await update(polling_profile="custom", polling_seconds=45, poll_boost=True)
    assert before + timedelta(minutes=10) <= device.poll_boost_until
    assert device.poll_boost_until <= datetime.now(timezone.utc) + timedelta(minutes=10)
    await update(poll_boost=False)
    assert device.poll_boost_until is None
    assert (device.polling_profile, device.polling_seconds) == ("custom", 45)
    device.poll_incident_until = before + timedelta(minutes=2)
    await update(polling_profile="inherit")
    assert device.polling_seconds is None
    assert device.poll_incident_until is None
