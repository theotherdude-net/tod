# Monitor Proxmox VE

The 9.16 SDK adapter uses the Proxmox VE HTTPS API. It makes a single read-only request to `GET /api2/json/cluster/resources` for each scheduled cluster snapshot. No SSH login, guest agent, SNMP configuration or software installation on the hypervisor is required for polling.

## Give TOD read access

1. In Proxmox VE, create a dedicated account in the PVE realm under **Datacenter → Permissions → Users**. It does not need an interactive login for token polling.
2. Create a role with `Sys.Audit`, `VM.Audit` and `Datastore.Audit`. Grant it to the user on the intended objects. For full cluster monitoring, use the root path with propagation. A narrower grant limits what the integration sees.
3. Create an API token for that user with privilege separation enabled. Grant the same read-only role to the token on the selected paths. Proxmox checks both sets of permissions. See [Proxmox user management](https://pve.proxmox.com/pve-docs/chapter-pveum.html).
4. Copy the token ID and value to a password manager. Use the format `USER@REALM!TOKENID=VALUE` without the HTTP header prefix. Keep the token out of Compose environment variables, source control, chat, screenshots and shell history.
5. For a cluster-issued certificate, obtain the public cluster CA from a trusted administrator. Use a DNS name or IP address in the server certificate. TOD verifies HTTPS and rejects redirects. Never copy a CA private key.

## Connect with the wizard

Apply migrations through 067. Migration 056 adds Proxmox support. Sign in as a super admin over HTTPS or localhost. Select the destination organization first. Everyone with device access in this organization can see the entries you enroll.

1. Open **Operate → Integrations → Connect Proxmox VE**. Enter a cluster name and an HTTPS origin such as `https://pve.example.org:8006`. Leave off the API path.
2. Paste the combined token and, if needed, the public CA certificate in PEM format. Select **Test connection**. Check the visible inventory and organization. This preview does not save the token.
3. Select **Connect and choose devices**. TOD checks access again and encrypts the token with the organization's OpenBao Transit key. The cluster now polls every five minutes. Closing at this step leaves it connected without enrolling any fleet devices.
4. Choose nodes, VMs and containers, then select **Save fleet**. You can return through **Manage fleet** on the cluster row. Storage remains under **View resources**.

**Connection settings** lets you replace a wizard-managed token. Re-enter the same origin and any required CA. Verify a successful sync before revoking the old token. To disconnect, remove enrolled entries from TOD first, select **Disconnect**, then revoke the token in Proxmox. File-managed connections use the server configuration below for rotation and disconnection. They also support **Manage fleet** when monitoring is enabled.

## Fleet and guest alerts

Open **Devices** and filter by **Proxmox VE**. Select a device for observed state, history, utilization and alerts. Guest traffic appears when counter samples permit. An empty IP is expected because the cluster inventory does not provide guest management addresses. If you enroll the host too, TOD uses it as the guest's upstream device and updates that relationship after migration. Names are assigned on enrollment. Removing an entry affects TOD only.

On **Traffic**, **Proxmox network** shows aggregate receive and transmit rates for the resource. Each chart interval displays the average and the visibility threshold uses the peak observed rate. A host or guest without usable counters can still report CPU and memory. Missing traffic samples do not imply zero traffic. To verify the query on an isolated migrated database run `python -m tests.isolated.controller_traffic` from the backend. The test creates temporary tables and checks tenant, cluster, site, guest, time and interface filters alongside UniFi uplinks.


Enable **Alert if stopped** separately for each VM or container expected to run continuously. A reported stopped, paused or suspended state opens a critical in-app alert under **Alerts → Active**. The first such reading can occur during enrollment. Repeated readings keep one event open. A running reading or disabling the option resolves it. A failed poll, missing guest or unknown state cannot open or clear a stopped-guest incident. Maintenance suppression prevents new incidents. This check uses state reported by the cluster and does not test services inside the guest.

### Email and HTTPS webhooks

In the same organization, open **Alert Rules → Notification Channels**. Add an email channel, an HTTPS webhook or both. Have the server administrator approve each destination in `NOTIFICATION_DESTINATIONS` using the organization UUID and exact origin. For private DNS receivers, include the approved IP addresses. See [notification destination settings](../DEPLOYMENT.md#trust-settings-for-the-9124-security-patch). Use **Test** on each channel before enabling guest alerts.

Each enrolled guest with **Alert if stopped** enabled uses all of that organization's email and webhook channels. There is no separate threshold rule or per-guest recipient list. TOD sends one firing notification per channel when it opens the incident, then one recovery notification when the guest reports running again. Disabling the switch closes an incident silently. An unknown state or repeated reading sends nothing.

Webhook payloads include `metric=proxmox_guest_stopped`, `status` (firing or resolved), device name and ID, the observed state in `value`, the expected state in `threshold` and the transition timestamp. Delivery is best effort after the database commit. Check the API logs if an alert appears in TOD without a notification. Failed deliveries do not roll back the incident or retry on unchanged readings.

## Alternative file setup

Place the combined token on one line in a private file owned by the API service user with mode 0600.

Choose a new UUID for the integration and the existing UUID of the destination organization. Use one binding per cluster. Keep its ID stable across restarts. Configure separate tokens and IDs for different customers. A scoped account may see only part of a cluster. Make sure the intended organization is allowed to see every resource the token can read.

Example `clusters.json` in a private directory outside the checkout

```json
[
  {
    "id": "00000000-0000-4000-8000-000000000005",
    "tenant_id": "00000000-0000-4000-8000-000000000001",
    "label": "Office virtualization",
    "origin": "https://pve.example.org:8006",
    "token_file": "/run/tod-pve/office.token",
    "ca_file": "/run/tod-pve/office-ca.pem",
    "monitor": true
  }
]
```

Omit `ca_file` for a certificate trusted by the API host. Use absolute paths inside the API container. The optional setting `monitor: false` allows live inventory preview through the API without scheduled polling. The origin must have no credentials, query string or API path.

Example Compose override

```yaml
services:
  api:
    environment:
      TOD_PROXMOX_FILE: /run/tod-pve/clusters.json
    volumes:
      - /etc/tod/proxmox:/run/tod-pve:ro
```

Recreate the API service with your existing Compose files and the override. Keep the private directory readable by the API user. Every API replica needs the same mounts. The scheduled monitor checks bindings every five minutes. To rotate a token, replace the private file atomically, verify a successful sync and revoke the old token. To disconnect, remove the binding and revoke its token in Proxmox. Observations expire after seven days.

## Check the result

As an organization administrator, open **Integrations → Proxmox VE → View resources**. Choose a resource to see its history. Filter by name, host, resource type or ID. **Settings → Device Credentials** identifies server-managed connections without displaying secrets.

| Resource | What to expect |
| --- | --- |
| Node | Status, CPU, memory, uptime and disk usage |
| QEMU VM or LXC container | Host, current state, provisioned disk, RAM capacity, CPU, memory, uptime and guest network rates when reported |
| Storage | Used space, capacity and utilization history by host and storage ID |

Guest disk capacity does not measure free space inside the guest. Shared storage may appear on several hosts. Do not sum those entries as independent capacity. Templates and network objects are excluded. Stopped guests remain visible. Unknown measurements appear as gaps. Guest RX and TX come from cumulative byte counters. Wait for two successful polls. Counter resets, host changes and long gaps interrupt rate calculation.

A failed sync keeps the last inventory and shows the error and last successful timestamp. When access is denied, check both ACLs. For a TLS error, check the CA mount and certificate name. For a missing guest, check its permissions and whether it is a template. A current sync confirms that the API responded, not that every guest is running.

TOD does not expose power, console or configuration actions. Limits are 100 bindings per file, 5,000 resources per cluster and an 8 MiB API response. Do not reuse an integration ID for a different cluster. A reused guest VMID in the same cluster can share history with the old guest.

## For your agent

> Configure read-only Proxmox VE monitoring in TOD 9.16. Confirm the organization, allowed cluster objects and trusted HTTPS origin. Use a separate privilege-separated token. Use the wizard or the documented private file mount. Confirm which resources to enroll and which guests should always run. Compare node, guest and storage counts to Proxmox. Verify two successive samples and report missing metrics. Leave the hypervisor, guests, firewall and existing integrations unchanged except for explicitly authorized monitoring access.
