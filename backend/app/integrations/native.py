"""Project TOD inventory without exposing device connection settings."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.models.device import Device

from .sdk import capabilities
from .sdk import DeviceRecord, Identity, InventoryPage


class NativeInventory:
    def __init__(self, db: AsyncSession, tenant_id: UUID):
        self.db = db
        self.tenant_id = tenant_id

    def _query(self):
        return (
            select(Device)
            .options(
                load_only(
                    Device.id,
                    Device.tenant_id,
                    Device.site_id,
                    Device.device_type,
                    Device.hostname,
                    Device.ip_address,
                    Device.status,
                    Device.model,
                    Device.routeros_version,
                    Device.firmware_version,
                    raiseload=True,
                )
            )
            .where(Device.tenant_id == self.tenant_id)
        )

    def normalize(self, device: Device) -> DeviceRecord:
        if device.tenant_id != self.tenant_id:
            raise ValueError("Device belongs to another tenant")
        state = getattr(device.status, "value", device.status)
        return DeviceRecord(
            identity=Identity(
                tenant_id=self.tenant_id,
                provider=device.device_type,
                integration_id=self.tenant_id,
                site_id=device.site_id,
                source_id=str(device.id),
            ),
            name=device.hostname,
            address=device.ip_address,
            model=device.model,
            firmware=device.routeros_version or device.firmware_version,
            status=state if state in ("online", "offline") else "unknown",
            source_state=state,
            capabilities=capabilities(device.device_type),
        )

    async def inventory(self, offset: int, limit: int) -> InventoryPage:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid page bounds")
        scope = Device.tenant_id == self.tenant_id
        total = await self.db.scalar(select(func.count()).select_from(Device).where(scope))
        devices = await self.db.scalars(
            self._query().order_by(Device.id).offset(offset).limit(limit)
        )
        records = [self.normalize(row) for row in devices]
        end = offset + len(records)
        return InventoryPage(
            devices=records, total=total, next_offset=end if records and end < total else None
        )

    async def candidates(self, page: InventoryPage) -> dict[str, list[DeviceRecord]]:
        if any(d.identity.tenant_id != self.tenant_id for d in page.devices):
            raise ValueError("Preview belongs to another tenant")
        addresses = {d.address for d in page.devices if d.address}
        if not addresses:
            return {}
        rows = await self.db.scalars(
            self._query().where(Device.ip_address.in_(addresses)).order_by(Device.hostname)
        )
        result: dict[str, list[DeviceRecord]] = {}
        for row in rows:
            result.setdefault(row.ip_address, []).append(self.normalize(row))
        return result
