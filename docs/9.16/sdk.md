# Integration SDK preview

The internal Python protocols and Pydantic records live in [sdk.py](../../backend/app/integrations/sdk.py). This first version ships adapters with the backend. It does not load third-party Python or execute user-supplied code.

## Adapter contract

- Bind each adapter instance to one tenant and source. Keep the provider, integration UUID, site ID and source device ID together. IPs and hostnames can change. Native records retain their TOD device UUID and use the tenant UUID as the native integration namespace.
- Implement `inventory(offset, limit)` with a page size of 1–100. Advance by the number of returned records and stop when `next_offset` is null. Preserve the vendor state alongside the normalized online, offline or unknown value.
- Advertise `latest_metrics` only if the adapter implements `latest(source_id)`. Report uptime in seconds, CPU and memory percentages, and uplink rates in bits per second. Keep a missing metric null. Keep the controller heartbeat separate from TOD retrieval time.
- Allowlist fields from the provider. Never include credentials, raw controller errors or configuration dumps. Use `IntegrationError` for operator-readable failures.
- [NativeInventory](../../backend/app/integrations/native.py) projects RouterOS and generic SNMP devices without changing the pollers. [UniFi](../../backend/app/integrations/unifi.py) implements the monitoring adapter and the restricted site update transport. See the [tests](../../backend/tests/unit/test_integrations.py) for sample data and a mock transport.

## Capabilities and health

Use `capabilities(provider)` in the SDK to declare shared inventory, health, traffic, alerts and reports. RouterOS adds configuration, backups, terminal and firmware operations. Generic SNMP exposes polling. UniFi adds latest metrics, clients, topology and site configuration. These are provider features. Check individual data availability and permissions before enabling an operation. An absent field must never become a zero measurement.

Organization admins can read `GET /api/tenants/{tenant_id}/integrations/health` for counts, gaps, latest successful contact, mode and advertised capabilities. Read managed agent health separately from `GET /api/tenants/{tenant_id}/agents`. See [agent enrollment](remote-agent.md).

## Minimal inventory adapter

```python
from app.integrations.sdk import DeviceRecord, Identity, InventoryPage, InventoryProvider

class Example:
    def __init__(self, tenant_id, integration_id):
        self.identity = Identity(tenant_id=tenant_id, integration_id=integration_id,
                                 provider="example", site_id=None, source_id="switch-1")

    async def inventory(self, offset: int, limit: int) -> InventoryPage:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid page bounds")
        row = DeviceRecord(identity=self.identity, name="Office switch")
        return InventoryPage(devices=[row] if offset == 0 else [], total=1)
```

The API constructs configured UniFi and [Proxmox VE](proxmox.md) sources. The [Proxmox adapter](../../backend/app/integrations/proxmox.py) identifies each resource by UUIDv5 of its binding ID and Proxmox resource ID. Its site namespace is the binding UUID. It caches one response per adapter instance so inventory pages and metrics describe the same snapshot. Stored snapshots add resource type, parent, capacity and counter-derived rates. The generic inventory, latest, monitor and history routes accept both providers. UniFi setup, clients, links, ports and configuration routes still require a UniFi binding. Wiring another provider requires a reviewed binding and factory in [integrations.py](../../backend/app/routers/integrations.py) and UI support. Test tenant boundaries, duplicate IDs, pagination, unknown states, omitted fields and failures.

## Administrative API

All paths use `/api/tenants/{tenant_id}/integrations`. Signed-in tenant administrators and super administrators can preview sites. External API keys are excluded for now. Only interactive super admins can manage UniFi connections.

| Method | Suffix | Response |
| --- | --- | --- |
| GET | (none) | Configured site labels, provider and identifiers |
| POST | `/unifi/setup` | Supply `api_key` with either `console_id` or private `local_ip` (optional `tls_name` and public `ca_pem`). Omit `site_id` to preview. Include `replace_id` on both requests for a managed site switch. Send `site_id` to recheck access and linked devices before saving |
| POST | `/{integration_id}/link` | Add 1–25 controller devices by source_ids to the selected organization (super admin) |
| GET | `/{integration_id}/ports` | Site devices and supplemental polling status (super admin) |
| POST | `/{integration_id}/ports/discover` | Preview IF-MIB interfaces using source_id, private address and read-only community (super admin) |
| POST | `/{integration_id}/ports/{source_id}/inspect` | Inspect a linked supplemental device at its stored address with its saved credential (super admin) |
| POST | `/{integration_id}/ports` | Repeat discovery and save the selected interfaces. Include an interfaces object mapping names to optional label strings (super admin) |
| PUT | `/{integration_id}/ports/{source_id}` | Revalidate and replace interface selections and labels using saved credentials (super admin) |
| GET | `/configuration/{device_id}` | Linked device details and site summaries, excluding Wi-Fi credentials |
| POST | `/configuration/{device_id}/settings/{section}` | Create from validated values. For a protected broadcast copy include the source template ID and revision. |
| DELETE | `/configuration/{device_id}/settings/{section}/{uid}` | Submit revision and confirm equal to the resource UUID. Disabled or inactive supported items only. |
| GET | `/configuration/{device_id}/settings/{section}` | List site resources for networks, wifi, dns, firewall, zones, acl or lists |
| GET | `/configuration/{device_id}/settings/{section}/{uid}` | Allowed scalar values and an opaque revision when editable |
| PUT | `/configuration/{device_id}/settings/{section}/{uid}` | Submit revision and changes keyed by returned field paths. Interactive super admin and managed site required. No arbitrary controller bodies. |
| GET | `/configuration/{device_id}/networks/{network_id}` | Name, revision and edit eligibility (super admin) |
| PUT | `/configuration/{device_id}/networks/{network_id}` | Rename with name and revision on a wizard-managed site (super admin) |
| DELETE | `/{integration_id}/ports/{source_id}` | Disable wizard polling and clear its community (super admin) |
| DELETE | `/unifi/{integration_id}` | Disconnect a UI-managed site and remove its encrypted key |
| GET | `/{integration_id}/inventory?offset=0&limit=25` | Page of devices with tenant-local address candidates |
| GET | `/{integration_id}/devices/{source_id}/latest` | Current device sample |
| GET | `/{integration_id}/clients` | Live connected clients, paginated |
| GET | `/{integration_id}/monitor` | Sync health and last complete inventory |
| GET | `/{integration_id}/devices/{source_id}/history` | Up to 2,016 recent observations |

## Nagios plugin support

The [Rust remote polling agent](remote-agent.md) runs native SNMPv3 and v2c polling and locally approved service checks independently of inventory adapters. See the [Nagios plugin guidelines](https://nagios-plugins.org/doc/guidelines.html).

Standalone discovery uses `POST /api/tenants/{tenant_id}/snmp-profiles/discover-interfaces` with `address` and `credential_profile_id` (interactive operator or above). Pass the selected name-to-label map as `interface_selection` during SNMP device creation. Use an empty string for a selection without a label.


### Site operations

The [site operations module](../../backend/app/integrations/site_operations.py) maps form fields to UniFi Network v1. Network and zone assignments use site-local IDs. Blackouts use Off or comma-separated weekday entries such as MON 01:00-06:00, SUN ALL. Read the current field set before updating. Use only returned keys. Creation and deletion require a wizard-managed site and super admin session. Verification reads the created item or refreshes the collection after removal. [Offline lifecycle tests](../../backend/tests/unit/test_site_operations.py) exercise all seven resource groups without contacting a controller.

Organization administrators can list device assignment metadata via GET `/api/tenants/{tenant_id}/credential-assignments`. The response omits credential material.


### Proxmox fleet API

Under `/api/tenants/{tenant_id}/integrations`, interactive super admins preview with `POST /proxmox/setup` and confirm with `save=true`. A replacement must include the managed binding's `replace_id` and original HTTPS origin. File paths are unavailable through the wizard. Use `DELETE /proxmox/{integration_id}` for an unlinked wizard connection.

Send `POST /proxmox/{integration_id}/fleet` without a body to review live candidates. Submit `selected` and `alerts` arrays of source UUIDs to enroll resources and set alert preferences for the selected guests. Omitted devices remain unchanged. Device rows use a unique tenant, binding and source tuple. Polling updates them under row locks. Only explicit guest state transitions affect `proxmox_guest_stopped`. Interactive users in the organization can read an enrolled device's seven-day history with `GET /proxmox/device/{device_id}`.
