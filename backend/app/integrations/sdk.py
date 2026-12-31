"""Read-only inventory contract shared by TOD and controller adapters."""

from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat


class IntegrationError(Exception):
    """Message is safe for an administrator. Never include upstream content."""


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Identity(Record):
    tenant_id: UUID
    provider: str
    integration_id: UUID
    site_id: UUID | None
    source_id: str = Field(min_length=1, max_length=255)


class DeviceRecord(Record):
    identity: Identity
    name: str
    address: str | None = None
    mac: str | None = None
    model: str | None = None
    firmware: str | None = None
    status: Literal["online", "offline", "unknown"] = "unknown"
    source_state: str | None = None
    capabilities: tuple[str, ...] = ("inventory",)


class InventoryPage(Record):
    devices: list[DeviceRecord]
    total: int = Field(ge=0)
    next_offset: int | None = None


class Radio(BaseModel):
    frequencyGHz: FiniteFloat | None = Field(default=None, ge=0)
    txRetriesPct: FiniteFloat | None = Field(default=None, ge=0, le=100)


class Sample(Record):
    radios: tuple[Radio, ...] = ()
    identity: Identity
    retrieved_at: datetime
    last_heartbeat: datetime | None = None
    uptime_seconds: FiniteFloat | None = Field(default=None, ge=0)
    cpu_percent: FiniteFloat | None = Field(default=None, ge=0, le=100)
    memory_percent: FiniteFloat | None = Field(default=None, ge=0, le=100)
    rx_bps: FiniteFloat | None = Field(default=None, ge=0)
    tx_bps: FiniteFloat | None = Field(default=None, ge=0)


class InventoryProvider(Protocol):
    """A provider instance is bound to one tenant and one configured source."""

    async def inventory(self, offset: int, limit: int) -> InventoryPage: ...


class MetricsProvider(Protocol):
    async def latest(self, source_id: str) -> Sample: ...


def capabilities(provider: str) -> tuple[str, ...]:
    if provider == "proxmox":
        return ("inventory", "latest_metrics", "topology", "storage", "history")
    shared = ("inventory", "health", "traffic", "alerts", "reports")
    return shared + {
        "routeros": ("configuration", "backups", "terminal", "firmware"),
        "snmp": ("snmp",),
        "unifi": ("latest_metrics", "clients", "topology", "site_configuration"),
    }.get(provider, ())
