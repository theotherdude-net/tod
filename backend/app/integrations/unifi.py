"""Local or explicitly configured Cloud Connector UniFi Network v1. Only an installation operator can bind a site."""

import asyncio
import ssl
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PrivateAttr,
    SecretStr,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from .sdk import capabilities
from .sdk import DeviceRecord, Identity, IntegrationError, InventoryPage, Sample


class PoE(BaseModel):
    standard: str | None = None
    enabled: bool | None = None
    state: str | None = None


class Port(BaseModel):
    idx: int = Field(ge=0)
    connector: str | None = None
    state: str | None = None
    maxSpeedMbps: int | None = Field(None, ge=0)
    speedMbps: int | None = Field(None, ge=0)
    poe: PoE | None = None


class RadioDetails(BaseModel):
    frequencyGHz: float = Field(gt=0, allow_inf_nan=False)
    wlanStandard: str | None = None
    channel: int | None = None
    channelWidthMHz: int | None = None


class InterfaceDetails(BaseModel):
    ports: list[Port] = Field(default_factory=list, max_length=512)
    radios: list[RadioDetails] = Field(default_factory=list, max_length=64)


class Console(BaseModel):
    _pem: str | None = PrivateAttr(default=None)
    _tls_name: str | None = PrivateAttr(default=None)
    _setup_key: SecretStr | None = PrivateAttr(default=None)
    model_config = ConfigDict(extra="forbid", frozen=True)
    origin: HttpUrl
    console_id: str | None = Field(None, pattern=r"^[a-zA-Z0-9:_-]{1,200}$")
    key_label: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    key_file: Path
    ca_file: Path | None = None

    @model_validator(mode="after")
    def cloud(self):
        if self.console_id and (str(self.origin) != "https://api.ui.com/" or self.ca_file):
            raise ValueError("Connector requires api.ui.com and system trust")
        if self.origin.host == "api.ui.com" and not self.console_id:
            raise ValueError("Connector requires a console ID")
        return self

    @field_validator("origin")
    @classmethod
    def https_origin(cls, v: HttpUrl) -> HttpUrl:
        if (
            v.scheme != "https"
            or v.path != "/"
            or any(x is not None for x in (v.username, v.password, v.fragment, v.query))
        ):
            raise ValueError("Use an HTTPS console origin without a path or credentials")
        return v


class Binding(Console):
    _encrypted_key: SecretStr | None = PrivateAttr(default=None)
    monitor: bool = Field(False, strict=True)
    project_status: bool = False
    snmp_links: dict[UUID, UUID] = Field(default_factory=dict)
    id: UUID
    tenant_id: UUID
    label: str = Field(min_length=1, max_length=100)
    site_id: UUID


def bindings(filename: str, tenant_id: UUID | None) -> list[Binding]:
    if not filename:
        return []
    try:
        entries = TypeAdapter(list[Binding]).validate_json(Path(filename).read_bytes())
        if len({x.id for x in entries}) != len(entries):
            raise ValueError("Duplicate binding")
        if len({(str(x.origin), x.console_id, x.site_id) for x in entries}) != len(entries):
            raise ValueError("Site already bound")
        targets = [(e.tenant_id, t) for e in entries for t in e.snmp_links.values()]
        if len(targets) != len(set(targets)):
            raise ValueError("Duplicate SNMP mapping")
        return [item for item in entries if tenant_id is None or item.tenant_id == tenant_id]
    except (OSError, ValueError):
        raise IntegrationError(
            "Check the connected service's configuration on the TOD server."
        ) from None


class _Device(BaseModel):
    id: UUID
    name: str | None = None
    model: str | None = None
    ipAddress: str | None = None
    macAddress: str | None = None
    firmwareVersion: str | None = None
    state: str | None = None


class _Page(BaseModel):
    offset: int = Field(ge=0)
    totalCount: int = Field(ge=0)
    data: list[_Device] = Field(max_length=100)


def _connection(console: Console) -> tuple[ssl.SSLContext, str]:
    try:
        key = console.key_file.read_text(encoding="ascii").strip()
        if console.key_label:
            (key,) = [
                line.partition(":")[2].strip()
                for line in key.splitlines()
                if line.strip().startswith(console.key_label + ":")
            ]
        if not key or not key.isprintable() or " " in key:
            raise ValueError("Invalid key file")
        return ssl.create_default_context(cafile=console.ca_file), key
    except (OSError, ValueError):
        raise IntegrationError("Check the UniFi key and CA files on the TOD server.") from None


def _managed_tls(console: Console):
    try:
        return ssl.create_default_context(cadata=console._pem)
    except (ValueError, ssl.SSLError):
        raise IntegrationError("Check the public UniFi certificate or CA bundle.") from None


async def _request(
    console: Console,
    path: str,
    transport: httpx.AsyncBaseTransport | None,
    *,
    network_update: dict | None = None,
    create: bool = False,
    delete: bool = False,
    **params: int,
) -> dict:
    if isinstance(console, Binding) and console._encrypted_key is not None:
        from app.services.crypto import decrypt_credentials_transit

        key = await decrypt_credentials_transit(
            console._encrypted_key.get_secret_value(), str(console.tenant_id)
        )
        tls = await asyncio.to_thread(_managed_tls, console)
    elif console._setup_key is not None:
        key = console._setup_key.get_secret_value()
        tls = await asyncio.to_thread(_managed_tls, console)
    else:
        tls, key = await asyncio.to_thread(_connection, console)
    headers = {"X-API-Key": key, "Accept": "application/json"}
    extensions = {}
    if console._tls_name:
        headers["Host"] = console._tls_name
        extensions["sni_hostname"] = console._tls_name
    prefix = f"v1/connector/consoles/{console.console_id}/" if console.console_id else ""
    endpoint = f"{console.origin}{prefix}proxy/network/integration/v1/sites{path}"
    try:
        async with (
            asyncio.timeout(45 if console.console_id else 15),
            httpx.AsyncClient(
                verify=tls,
                trust_env=False,
                follow_redirects=False,
                timeout=35 if console.console_id else 8,
                transport=transport,
            ) as client,
        ):
            async with client.stream(
                "DELETE"
                if delete
                else "POST"
                if create
                else "PUT"
                if network_update is not None
                else "GET",
                endpoint,
                json=network_update,
                params=params,
                headers=headers,
                extensions=extensions,
            ) as response:
                if response.status_code in (401, 403):
                    raise IntegrationError(
                        "UniFi denied access. Check the key and site permissions."
                    )
                if response.status_code == 429:
                    raise IntegrationError("UniFi is limiting requests. Try again later.")
                if response.status_code == 409:
                    raise IntegrationError(
                        "UniFi reports a conflict or dependency. Review the site."
                    )
                response.raise_for_status()
                if delete:
                    return {}
                data = bytearray()
                async for block in response.aiter_bytes():
                    data.extend(block)
                    if len(data) > 2_000_000:
                        raise IntegrationError("UniFi response exceeds the preview limit.")
                return TypeAdapter(dict).validate_json(data)
    except (TimeoutError, httpx.TimeoutException):
        raise IntegrationError("UniFi did not respond in time.") from None
    except httpx.HTTPError:
        raise IntegrationError(
            "Check the controller address, site, TLS certificate and Network API version."
        ) from None
    except ValidationError:
        raise IntegrationError("UniFi returned an unexpected response.") from None


class Site(BaseModel):
    id: UUID
    name: str


class _Sites(BaseModel):
    offset: int = Field(ge=0)
    totalCount: int = Field(ge=0)
    data: list[Site] = Field(max_length=100)


async def list_sites(
    console: Console, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[Site]:
    """Operator setup only. Never expose the console's tenant list via a tenant route."""
    sites: dict[UUID, Site] = {}
    for _ in range(100):
        offset = len(sites)
        try:
            page = _Sites.model_validate(
                await _request(console, "", transport, offset=offset, limit=100)
            )
        except ValidationError:
            raise IntegrationError("UniFi returned an invalid site list.") from None
        if page.offset != offset or not page.data and page.totalCount > offset:
            raise IntegrationError("Unexpected site pagination.")
        for item in page.data:
            if item.id in sites:
                raise IntegrationError("Duplicate site returned. Refresh the site list.")
            sites[item.id] = item
        if len(sites) >= page.totalCount:
            return list(sites.values())
    raise IntegrationError("UniFi site list exceeds the setup limit.")


class UniFi:
    def __init__(self, binding: Binding, *, transport: httpx.AsyncBaseTransport | None = None):
        self.binding = binding
        self.transport = transport

    def _identity(self, source_id: UUID) -> Identity:
        b = self.binding
        return Identity(
            tenant_id=b.tenant_id,
            provider="unifi",
            integration_id=b.id,
            site_id=b.site_id,
            source_id=str(source_id),
        )

    async def _get(self, path: str, **params: int) -> dict:
        return await _request(
            self.binding,
            f"/{self.binding.site_id}/devices{path}",
            self.transport,
            **params,
        )

    async def inventory(self, offset: int, limit: int) -> InventoryPage:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid page bounds")
        try:
            page = _Page.model_validate(await self._get("", offset=offset, limit=limit))
        except ValidationError:
            raise IntegrationError("UniFi returned an invalid inventory page.") from None
        end = offset + len(page.data)
        if (
            page.offset != offset
            or len(page.data) > limit
            or len({d.id for d in page.data}) != len(page.data)
            or (not page.data and end < page.totalCount)
        ):
            raise IntegrationError("UniFi returned an inconsistent page. Refresh the inventory.")
        devices = []
        for d in page.data:
            devices.append(
                DeviceRecord(
                    identity=self._identity(d.id),
                    name=d.name or d.model or d.macAddress or str(d.id),
                    address=d.ipAddress,
                    mac=d.macAddress,
                    model=d.model,
                    firmware=d.firmwareVersion,
                    status={"ONLINE": "online", "OFFLINE": "offline"}.get(d.state, "unknown"),
                    source_state=d.state,
                    capabilities=capabilities("unifi"),
                )
            )
        return InventoryPage(
            devices=devices,
            total=page.totalCount,
            next_offset=end if end < page.totalCount else None,
        )

    async def latest(self, source_id: str) -> Sample:
        device_id = UUID(source_id)
        data = await self._get(f"/{device_id}/statistics/latest")
        uplink = data.get("uplink") or {}
        if not isinstance(uplink, dict):
            raise IntegrationError("UniFi returned invalid uplink statistics.")
        try:
            interfaces = data.get("interfaces") or {}
            if not isinstance(interfaces, dict):
                raise IntegrationError("Invalid interface statistics.")
            return Sample(
                radios=interfaces.get("radios") or [],
                identity=self._identity(device_id),
                retrieved_at=datetime.now(UTC),
                last_heartbeat=data.get("lastHeartbeatAt"),
                uptime_seconds=data.get("uptimeSec"),
                cpu_percent=data.get("cpuUtilizationPct"),
                memory_percent=data.get("memoryUtilizationPct"),
                rx_bps=uplink.get("rxRateBps"),
                tx_bps=uplink.get("txRateBps"),
            )
        except ValidationError:
            raise IntegrationError("UniFi returned invalid device statistics.") from None

    async def details(self, source_id: str) -> tuple[str | None, dict | None]:
        details = await self._get(f"/{UUID(source_id)}")
        link = details.get("uplink") or {}
        try:
            if str(details["id"]) != source_id:
                raise ValueError
            parent = str(UUID(link["deviceId"])) if link.get("deviceId") else None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise IntegrationError("Invalid uplink details.") from None

        try:
            interfaces = InterfaceDetails.model_validate(details.get("interfaces") or {})
        except ValidationError:
            return parent, None
        return parent, interfaces.model_dump(mode="json")

    async def clients(self, offset: int, limit: int):
        data = await _request(
            self.binding,
            f"/{self.binding.site_id}/clients",
            self.transport,
            offset=offset,
            limit=limit,
        )
        try:
            page = ClientPage.model_validate(data)
            if (
                page.offset != offset
                or len(page.data) > limit
                or (not page.data and offset < page.totalCount)
            ):
                raise ValueError
            return page
        except ValueError:
            raise IntegrationError("Invalid connected client page.") from None


class Client(BaseModel):
    id: UUID | None = None
    name: str | None = None
    type: str
    ipAddress: str | None = None
    connectedAt: datetime | None = None
    uplinkDeviceId: UUID | None = None

    @model_validator(mode="after")
    def require_device_id(self):
        if self.id is None and self.type != "TELEPORT":
            raise ValueError("Missing client ID")
        return self


class ClientPage(BaseModel):
    offset: int = Field(ge=0)
    totalCount: int = Field(ge=0)
    data: list[Client] = Field(max_length=100)
