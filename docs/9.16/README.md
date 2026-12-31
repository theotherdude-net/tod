# 9.16 operator guide

[Offline licensing and organization ownership](licensing.md) · [9.16.0 release notes](release-notes.md)

[Bulk operations, configuration comparisons and gateway impact](bulk-operations.md)

The sun selects Beacon and the moon selects Sonar. The theme switch uses icons only. Hover or use the command palette to find themes by name. On wide screens, the sidebar holds the main navigation and the header has a search button for devices and commands (⌘K or Ctrl+K). Hide the sidebar to bring back the four quick links in the header. Smaller screens show these links by default. The navigation button opens the full menu. The live indicator in the header shows the event stream connection.

Before upgrading, take a database backup. Migration 061 adds site and tag references to alert rules. Apply it before starting the updated API. Keep API workers on the same version. Earlier workers cannot interpret those scopes. Before rolling back, reassign or remove site and tag rules using the current version. The downgrade refuses to silently widen them.

Use matching 9.16.0 images and apply migrations through 067 before starting the API. See [Docker installation and upgrade checks](rks-boundary.md#docker-installation-and-upgrade-checks) to verify the packaged search engine and notices. See also [remote SNMP and Nagios checks](remote-agent.md).

## Local tools and operational history

[Choose an adaptive polling profile](../CONFIGURATION.md#adaptive-polling-in-916)

Apply migration 064 before the new poller starts. Existing devices keep their server interval. Profiles are opt-in under **Devices → Edit**.

Register your public key in **Settings → Terminal access**. [Open the SSH operator terminal](terminal.md) for fleet triage, device details and live traffic charts. Select a device, press **g**, then choose an interface. Press **?** for the view menu.

[Use built-in RKS search, incident notes, SSH terminal history and local model tools](local-models.md). Live reads require organization-scoped keys. Monitoring works without model access. Developers should follow the [RKS integration rules](rks-boundary.md).

[Grant an MSP read-only evidence access to individual sites](local-models.md#msp-site-grants) for an approved comparison across organizations.

[Check a device with the local companion](local-models.md#check-a-device-before-diagnosing-it) to review coverage, upstream status and earlier resolutions. Mac users can cross-check a finding with local MLX weights.

[Review historical alerts](local-models.md#review-an-incident-opening) and [search operator-confirmed resolutions](local-models.md#build-a-resolution-library) from your organization.

## Download a RouterOS backup

Open **Devices → device → Config** in Standard mode. Under **Config Backups**, choose
**Export** for a readable RouterOS script (.rsc) or **Binary** for the router backup (.bin).
The filename includes the device name and the first eight characters of the revision.
Keep downloaded files private. TOD removes its storage encryption on download.

**Backup Now** creates a new revision. To compare two exports, select each revision and
choose **Compare selected**. Restore also requires the export. A missing file is marked
unavailable. If both are missing, the timeline keeps the date and revision for reference
and offers no actions. Check the Git storage mount and system backups before replacing
any data. Restoring database records alone cannot recreate the files.

## RouterOS firmware

Use **Firmware** to refresh the catalog, verify the device and channel, and upgrade one device first. TOD recognizes CHR x86_64 and downloads the unsuffixed x86 package. The updater needs reachable pinned SSH, backup and SFTP access, permission to reboot and a writable firmware cache. For staging create `docker-data/staging-firmware-cache` with ownership matching the API container user before startup. Check the recorded backup, job completion, reported version and return of telemetry before moving on. See the [SNMPv3 migration notes](remote-agent.md#verify-a-deployment).

## Work across the fleet

Use the sidebar for **Overview**, **Devices**, **Network** and **Alerts** in Beacon and Sonar. The navigation button or `[` toggles the sidebar. Choose an organization in the header to see its live event status. With **All organizations** selected, Devices, Network and Overview refresh every 30 seconds. TOD hides the event indicator because each live stream belongs to one organization. Settings and sign out are in the sidebar.

**RouterOS** groups Templates, Firmware and Bulk Commands. The sidebar hides this group when a populated fleet has no MikroTik devices. An empty fleet keeps the tools visible for setup. Config Editor is separate because it also supports UniFi. If Devices, Network or Overview fails to load, select **Retry**. A failed request does not establish whether any device is down.

- **Overview** shows the first firing alert returned for the selected organization beside its recorded branch. With no matching alert it prioritizes a device needing review, then a chart candidate. Select a branch member to inspect its own status, last contact and upstream context. A pinned selection stays in the address. Choose Overview to return to the automatic selection. Other active alerts remain accessible. **Detailed dashboard** opens the previous dashboard.
- **Devices** searches the scoped fleet by hostname, IP, model, site, organization, platform or status. **Needs review** includes offline, unknown and stale devices. The displayed device ID follows your selection in the address. Browser history keeps search text, site and page locally. A copied link opens the device without transmitting the free-text filter. Select the right organization before opening a link. **Device details** opens the full device page. **Manage inventory** opens enrollment and bulk actions.
- **Network** shows recorded upstream assignments, enabled WireGuard routes, Proxmox hosts and recent UniFi uplinks. UniFi links expire after 15 minutes without a fresh inventory. When only one branch matches, select a member to inspect it beside the branch. Unknown links stay unconnected. A shared path is a reason to investigate, not proof of a shared fault. **Discovery & Dude maps** opens the original topology.
- **Alerts** separates Active, Maintenance and History for the organization selected in the header. An acknowledged alert may still be firing. An empty result applies only to the selected scope and severity. On failure use **Retry**. Previous results can remain visible with their timestamp. **Wireless** shows up to ten issues across organizations. Open a hostname to inspect it in Devices. Select one organization for signal and client counts.

With **All organizations** selected, **Map** includes devices with coordinates across the fleet. Select a marker to open its details. The card stays visible when you pan or zoom, even when the marker joins a cluster. Select a cluster to zoom in. For clusters of up to 12 devices, you can also choose a device by hostname and IP address from the list. Open the hostname in the details card to view the device in its organization. On that organization's map, **Config Editor** opens the selected online RouterOS or UniFi device.

**Reading the map.** The large number counts all devices in the cluster. A red badge such as **3↓** means three devices are offline outside maintenance. Hover for online, offline and maintenance counts. Unknown devices appear separately when present. A blue marker means maintenance with alert suppression. Open the marker to see actual reachability.

- Amber means a mix of offline and online or unknown devices. Red means every device outside maintenance is offline.
- Green means at least one device is online with no unplanned outages. Gray means the only devices outside maintenance are unknown. Blue means the entire cluster is under maintenance.

**Update timing.** In both organization views, a visible map checks status every three seconds after the initial fleet load. Device polling and failure detection happen first. Brief changes between checks may not appear. The map keeps your zoom and position during status changes. A stale warning means the last view may be out of date. Checks resume automatically. Reopen the map to refresh coordinates or card metrics after editing a device.

With **All organizations** selected, **Traffic** ranks devices across the fleet. Switching to a smaller organization keeps the traffic page within the available results. For **Templates**, **Alert Rules** and **Alerts**, choose an organization in the header first. Switching organizations closes open template and rule editors, so save any changes first.

**Planned maintenance.** Apply migration 065 before starting the API. Pending notifications survive API restarts. In **Maintenance**, choose the organization, devices and start and end times. With **Suppress alerts** enabled, device status still shows reachability alongside a Maintenance label. Check **Alerts → Maintenance** for open alerts, including those already firing when work began. These alerts leave Active, the overview and site counts. TLS certificate and SSH host-key changes remain actionable.

Polling, metric history and rule evaluation continue. Ordinary notifications are muted during the window. A genuine recovery is recorded in History. Opening a window never resolves a fault. As soon as the last applicable suppressing window ends or is deleted, the API uses the latest evaluated state. Still-open faults return to Active with their original timestamps and acknowledgement or silence settings. Dashboards refresh on their usual cadence. If an outage or threshold breach first fires during maintenance and remains open after the last window, TOD sends a firing notification with its age and the window end time. This uses the latest evaluated state, even without another poll. An earlier incident does not page again, and an incident that clears within maintenance stays quiet. A manual silence delays delivery. TOD retries unsuccessful firing channels every five minutes while the incident remains open. Only channels that accepted the delayed notice and are still eligible receive the recovery. Delivery is best effort. A crash between external acceptance and the database commit can cause a duplicate. Check Last Seen if the device was unreachable. For automation, use `status=maintenance` on the organization or device alert list and `in_maintenance` on device responses.

On phones, **Alerts** places actions below the incident and labels the fired and resolved times in History. In **Firmware**, expand a version group to scroll through its device columns. The group upgrade button is separate.

In **Config Editor**, a single RouterOS entry shows all its properties in a grid that wraps to fit the available width. For multiple entries, select a row to expand its properties. Edit and delete stay beside the entry for users with write access.

**Settings** and **SNMP Profiles** show two columns on wide screens and stack on smaller screens. SNMP profile actions stay visible without hovering. Choose **Settings → Password & Security → Change password** to open the form. The browser loads the strength checker and its dictionaries only when you open the form.

**Device details** uses the available width across platforms and sections. On wide screens, Overview shows interface utilization beside device information. Health charts reflow as the window changes size. Select **Devices** there to return to the selected record. On phones, choose a section above the chart. SNMP and UniFi offer Overview, Health, Traffic and Alerts. RouterOS adds configuration and remote access where authorized. Proxmox opens resource history and alerts directly.

Overview shows measured zero rates and groups interfaces without recent readings under an expandable list. A dash means one direction is unknown. Gauge speeds marked **Est.** are estimates based on the interface name. RouterOS **Logs** shows the newest matching entries first. The limit applies after topic and text filters.

### Reading an incident

Snapshot time tells you when the fleet view refreshed. Last contact comes from the device record. An online record with missing or overdue contact is marked **Stale** and excluded from the current online count. The **Contact stale after** preference defaults to 10 minutes in this browser. Choose a window longer than your slowest polling cycle plus an allowance for delay. This preference affects the three workspace views and the age warning for chart intervals. It does not change polling, alert rules or the independent sample window in Fleet Health.

When an AP stops reporting, compare its last contact with the upstream device and the other devices on that branch. Compare the number reporting online with the total across all downstream pages. Alert count and device count can overlap. TOD shows recorded alert and contact times and does not invent a timeline of individual checks.

For traffic, check the chart device and interface. The initial chart favors a recorded upstream when available. Select a different chart device to investigate further. Within the visible interfaces, the chart prefers one with traffic, then one with measured zero rates. You can still select an interface with missing rates. The solid line is receive and the dashed line is transmit. The workspace displays the last hour in one-minute buckets. Gaps mean no rate was returned for that bucket, which can be normal with slower polling. Peak averages are the highest plotted interval averages. Old rates are labeled, and a missing sample is different from a measured zero. Lower **Minimum peak** if all interfaces are filtered out.

### Remote access from a device

Choose **SSH** to open a shell on the device. A clean logout (such as `quit` on RouterOS) closes the terminal and returns you to the device page. If the connection drops, use **Reconnect** to start a new shell or **Close SSH** to dismiss the terminal.

For browser-based WinBox, choose **Remote**. On a busy disk, Remote WinBox allows up to 90 seconds for Xpra to serve its browser client and complete a binary WebSocket handshake. If no desktop appears within 30 seconds, TOD attempts to refresh your sign-in and reload the display once. Use **Reconnect** to retry the display without starting another session. The session opens expanded to fill the browser tab. **Minimize** and **Maximize** change the view without ending the session. Select **Close session** when finished.

### Moving between the web app and SSH

Press **?** for shortcuts or **⌘K** on a Mac and **Ctrl+K** on a PC for the command palette. Type part of a device name, address, platform or site. The palette searches the selected organization or the authorized all-organizations view, even if you have never opened the device. It shows up to 15 matches and the total. Refine the query or use Devices to page through all results. Selecting a device opens its details.

| Task | Web | [SSH terminal](terminal.md) |
| --- | --- | --- |
| Overview | **g d** | **0** |
| Devices | **g v** | **1** |
| Find a device | **/** in Devices or Network | **/** on the main list, then Enter |
| Select and open | **j** or **k** on the current Devices page, then Enter | **↑↓** then Enter |
| Find stale or unavailable devices | **Needs review** in Devices | **!** from the main list |
| Network | **g t** | **n** for recorded dependencies |
| Firing alerts | **g a** | **2** |
| Traffic and health | Open the device and select its charts | **g** for interfaces, **c** for CPU and memory |

Press the two keys in sequence within one second. Leave the search field before using navigation shortcuts. Enter activates a focused button or link first. The browser uses its saved contact threshold. SSH uses the ten-minute default. The web app supports organization switching and administrative changes. Each SSH session is scoped to one organization.

### Hundreds of devices

The directory displays 15 matches per page. Network displays six groups per page and five downstream devices per group. A device with both a parent and children can appear in two groups. Filtering keeps immediate relationships visible, so the number of visible nodes can exceed the number of matches. Following a dependency link opens the page containing the target.

Overview, Devices and Network have a 30-second fallback refresh. While connected, the browser batches routine status reports for up to ten seconds per organization. An offline transition or observed recovery advances the batch to one second. If a request is still running, the next batch waits for it to finish. Alert, configuration and firmware events bypass the batch. Traffic chart data refreshes every 30 seconds and fleet peak rankings every two minutes.

The web client requests `include_metrics=false` on the event stream because it reads charts from the metrics API. Other event consumers still receive raw metric events by default. This setting has no effect on router polling or metric storage.

Overview, Devices and Network request a bounded page from the API. Search covers the full selected organization or the authorized all-organizations view. Chart selection returns at most 25 choices. The server still reads and orders the scoped device rows per request, so CPU and memory grow with fleet size. The detailed dashboard and initial map load use the full fleet summary. Subsequent map checks use `GET /api/fleet/map-status` with an optional `tenant_id`. Only super admins can omit it. The response contains the mapped count and exceptions keyed by device ID. An omitted mapped device is online outside maintenance. The server reads mapped statuses and maintenance under each organization's scope, so query cost grows with organizations and devices. A changed mapped count triggers an inventory refresh.

Traffic, Config Editor, Operations and remote-agent assignments use the smaller `GET /api/fleet/inventory` response. It contains device identity, organization, address, model, status, device type and UniFi linkage. This browser endpoint requires a personal session. Set `tenant_id` for one organization. Only a super admin can omit it for the whole fleet. Existing fleet summary routes retain their fields and access rules.

Traffic adds `peak_range` when sorting by peak (1h, 6h, 24h or 7d). PostgreSQL computes rates from consecutive samples on the same interface, reduces them to a peak per device and combines those peaks with UniFi and Proxmox observations. Missing rates remain distinct from zero. The one-hour ranking reads raw counters. Longer rankings and interface charts over six hours through seven days reuse completed 15-minute windows. The API checks once a minute and processes up to four windows per pass, newest first. Migration 066 adds these tables. No operator setup is required.

Each summary stores the first and last counters, peak, sums, counts and maxima. Queries calculate the rate between windows and weight averages by sample count. Partial windows, late data awaiting a rebuild and gaps in backfill use raw samples. TOD expires summaries after seven days. Raw retention and the UniFi and Proxmox rate sources are unchanged.

For an all-organizations ranking, TOD reads each organization’s metrics in its own database context and combines the peaks. A timeout applies to the whole ranking so an incomplete fleet cannot appear as a finished ranking.

For slow storage, choose **Device name** to load only the visible devices’ charts without scanning fleet history. The web inventory request allows 15 seconds for peak ranking. If that expires, use **Show by device name** or **Retry**. A failed ranking stops its periodic refresh. Previously loaded results are labelled when a refresh fails. Successful rankings stay fresh for two minutes.

## WireGuard downstream services

[Choose and test services behind a gateway](wireguard-services.md) during onboarding or from **VPN → Downstream monitoring**. Review the plan before applying it on a managed RouterOS gateway or saving it for manual setup. Existing mappings retain their manual ownership. Migration 057 records the selection and ownership.

## Proxmox VE

[Connect a Proxmox VE cluster](proxmox.md) to see hosts, guests, storage and guest traffic history. Select **Integrations → View resources** on the Proxmox VE row. Super admins can use **Connect Proxmox VE** or a private server binding. Use **Manage fleet** to enroll nodes and guests and enable individual stopped-guest alerts. Guest incidents and recoveries use the organization’s [email and webhook channels](proxmox.md#email-and-https-webhooks). Proxmox access stays read-only.

## Integration health

Select one organization and open **Operate → Integrations** as an organization administrator or super admin. **Manage devices** opens the inventory for RouterOS and standalone SNMP setup. **Connect UniFi** opens setup directly. Choose **Manage site** on an existing UniFi row for inventory, monitoring, clients and optional SNMP interfaces. Use **Enroll agent** for [outbound remote polling with the Rust agent](remote-agent.md).

Each row represents one data source. A UniFi AP with supplemental SNMP ports appears under both. Count unique devices in **Devices**. Native rows show the newest contact and flag offline or missing contacts and samples older than ten minutes. For hybrid devices the SNMP row uses recent interface samples. Controller rows show the last successful inventory, monitoring state, errors and devices with incomplete data. Sources and device names refresh every 30 seconds. Agent results refresh every 15 seconds. The sidebar checks which device families are present every 30 seconds.

The navigation menu hides RouterOS-only tools when a populated organization has no RouterOS devices. The Config picker includes online RouterOS and linked UniFi devices. Controller permissions and the operation preview still determine which changes are available. SNMP alone provides monitoring.

**Metrics summary** in PDF and CSV groups samples by device and source. A device can have more than one row. Each SNMP poll timestamp counts once per device, regardless of interface count. Missing resource metrics stay blank or show a dash. Controller history covers up to seven days. Inventory uses the software version when available and otherwise shows firmware.

## Find credentials and integrations

Select an organization and open **Settings → Device Credentials → Credential Profiles** as an organization administrator. Device assignments show whether a device has its own encrypted login, uses a shared profile or has a site connection. An empty shared profile list is normal when credentials were saved per device. The page never displays saved secrets. **SNMP collection profiles** define measurements. **Settings → API Keys** manages inbound access to TOD.

Choose **Integrations** on Credential Profiles to use the same UniFi wizard available under Devices. A super admin manages connections. UniFi keys belong to the organization’s site connection and do not appear among keys issued by TOD.

## Connect UniFi

1. Sign in as a super admin over HTTPS or a secure localhost tunnel. Select the destination organization and open **Integrations → Connect UniFi**. For a site already in TOD, use **Change connection** below.
2. Choose how TOD should reach your controller. Select **Test and list sites** to check access without saving.
   - **Local Network** connects directly over HTTPS on port 443. Enter the controller’s private LAN IPv4 address and a dedicated local key from **UniFi Network → Integrations**. If the certificate names a hostname instead of the IP, enter that name as well. TOD connects to the IP and verifies the certificate against the name. No Docker DNS change is needed. For a private CA or self-signed console, upload the trusted public PEM after independently confirming its fingerprint. Never upload a private key. Use **Change connection** to replace a renewed self-signed certificate.
   - **Site Manager** uses the console ID and a dedicated Site Manager key. TOD sends requests to Ubiquiti at `api.ui.com`. Choose the least access needed for monitoring.
3. Confirm the site. Choose **Connect site**. TOD rechecks access and stores the key using the tenant’s OpenBao Transit key. Open **Inventory** immediately or allow five minutes for **Monitoring** to populate.

4. In **Choose devices to monitor**, select devices individually or select the current page (up to 25). Choose **Add to Devices**. TOD verifies the selection with UniFi and adds the batch in one transaction. It skips unavailable checkboxes and refuses conflicts without overwriting existing devices. **Open device** takes you to the linked record. A UniFi device needs no SNMP credentials for controller monitoring.
5. For an SNMP-capable device, select **Optional SNMP setup** for per-port graphs. You can also return to **SNMP interfaces** later.

**Manage site → Connection settings → Disconnect site** removes the saved connection and key. Existing observations age out after seven days. Revoke the key where you created it if it is no longer needed. File-managed sites remain under server control. A site can only be connected once per console.

Connecting a site alone keeps its devices in Integrations. The wizard supports controller monitoring across models. Manual mappings to unrelated pre-existing records use the file setup below.

### Change connection without losing history

On the managed site’s row, choose **Manage site → Connection settings → Change connection**. Select the destination mode and enter its credentials. Test the connection and review the matched devices. TOD requires the original Network site ID and every linked device ID. If the controller reports a different site or is missing a device, cancel and check its inventory and key permissions.

**Save connection** rechecks the links and replaces the encrypted key in place. Site and device IDs, SNMP profiles and existing history stay in place under their normal retention rules. There is no automatic fallback. Check **Integrations** after the next five-minute poll and open **SNMP interfaces → Open traffic graphs**. To switch back, repeat with the previous connection type and a valid key. Use this same flow to rotate a key before revoking the old one.

### Discover SNMP interfaces

For standalone devices, use **Devices → Manage inventory → Add Device → SNMP**. Enter the device IP and an optional display name, choose a saved SNMP v2c or v3 credential profile and select **Discover interfaces**. You can also skip discovery and select **Add Device** to use the generic SNMP profile. Saving a device queues it for polling. Check its status and Last Seen for confirmation. Selecting interfaces keeps generic system and health polling and replaces the default interface group with your selection.

For UniFi, open **Devices → Manage inventory → Integrations → UniFi**, select the site and choose **SNMP interfaces**. Select a device and supply its private LAN IPv4 address and read-only v2c community. The poller must reach UDP 161. Use HTTPS or localhost for credential entry and a trusted management network for v2c, which sends the community in clear text. Choose **Discover interfaces**. Existing file-managed supplemental profiles support read-only inspection.

1. Filter the preview by name, alias or type. Ethernet and SFP candidates are preselected, including down links. Verify the suggestions. Type and name are hints, especially on virtual switches and mesh APs. A physical Ethernet graph on a mesh AP may legitimately show little traffic.
2. Include wireless, VLAN, bridge, tunnel or other interfaces as needed. An ambiguous name or missing RX/TX pair cannot be selected. The poller prefers 64-bit counters and accepts paired 32-bit counters, which can wrap between polls on busy links.
3. Optionally enter a display label. Graphs retain the original interface name for history. Save the device or choose **Enable SNMP**. TOD checks the selection again before saving. For UniFi it reuses the linked device or creates one when needed, and keeps the controller as the source of health and uplink data.
4. Allow up to five minutes for profile refresh and at least two successful polls. Open **Devices → device → Device details → Traffic**. The poller resolves names every cycle using IF-MIB ifName with ifDescr as fallback. Index changes alone do not break history. New names require explicit selection. Renames start a new series. Avoid summing an uplink with its underlying ports, bridges or VLANs.
5. For a wizard-managed UniFi device, **Disable SNMP** clears its community while preserving UniFi polling and history. To change the selection or labels, choose **Discover interfaces**, adjust the saved choices and select **Save interfaces**. The stored address and credential stay in place. Disable SNMP before disconnecting the site.

Port numbers are separate from interface indexes. TOD maps the verified Dream Router 7 layout only when both the five expected interface names and controller port numbers are present. Other devices use their reported interface names. Keep MikroTik devices on native RouterOS polling for configuration and backup features.

### Traffic visibility

**Minimum peak** filters the fleet and device Traffic views. By default an interface appears if either direction reaches 1 kbps during the selected range. Choose 10 kbps, 100 kbps, 1 Mbps or **Show all**. The browser remembers your choice. Selecting an individual interface bypasses the filter. Filtering leaves polling and stored history intact. On mesh access points compare wireless station or backhaul counters with the radio counters. Ethernet may be quiet. Label the link you confirm and avoid adding overlapping counters.

### Config editor

Choose an online device under **Config**. RouterOS uses its native menus. For linked UniFi devices, organization administrators can inspect reported ports and radios, site networks and Wi-Fi broadcasts. Site settings affect the whole site, even when opened from one access point. Devices without a configuration provider show monitoring only.

On wizard-managed sites, a super admin can edit supported user-defined items with a write-capable UniFi key. Keep monitoring keys read-only unless you intend to make changes. TOD can show the form before knowing whether UniFi will accept a write. Choose a section, choose **Review settings**, change fields and choose **Review changes**. Check the site and before/after values before choosing **Apply to site**. Applying changes can disconnect users or interrupt management access. There is no automatic rollback.

| Section | Editable settings when present |
| --- | --- |
| Networks | Name, enabled state, VLAN ID, isolation, internet access, mDNS forwarding, cellular backup, DHCP lease duration, domain and ping conflict detection, firewall zone where supported |
| Wi-Fi | SSID, enabled state, visibility, client isolation, band steering, multicast conversion, U-APSD, ARP proxy, BSS transition, multi-link operation, device name advertising and 2.4 GHz channel and DTIM locks, network assignment and blackout schedule |
| DNS | Supported A, AAAA, MX and targetDomain CNAME records. Domain, enabled state, address or target, priority and TTL where present |
| Firewall policies | Name, existing description, enabled state, logging, flow reporting and supported match conditions |
| Firewall zones | Name |
| ACL rules | Name, existing description and enabled state |
| Traffic lists | Name |

Only existing, recognized fields are offered. Default networks, system items, unsupported schemas and incomplete or masked Wi-Fi security settings stay read-only. The Wi-Fi editor supports selected personal and open configurations. Passphrases stay between TOD and the controller. Use UniFi Network for credential changes, port profiles, individual radio settings and reordering.

### Create, assign and remove site items

Choose **Create new** and review the site and values before submitting. TOD can create unmanaged VLANs, A and AAAA records, empty firewall zones, port lists, IPv4 block ACLs from one network and block policies between two zones. Policies can target TCP or UDP destination ports. Leaving ports blank matches every port. New networks, broadcasts, records, ACLs and policies start disabled. Verify the scope before enabling them.

For Wi-Fi, open a supported protected broadcast and choose **Create Wi-Fi from this broadcast**. The new SSID copies security including the passphrase, AP selection and schedule. Choose the native or a specific network. To use a new passphrase or create the first SSID, use UniFi Network.

- **Assignments** let you move a broadcast to another site network or change the zone of a supported network. Check reachability first.
- **Wi-Fi off schedule** uses site time. Choose an entire day or one same-day interval per weekday. Set all days to on to remove the schedule. The editor leaves complex schedules intact. An enabled schedule does not turn on a disabled SSID.
- **Firewall conditions** include zones, IP version, connection states, simple TCP/UDP matches, one network on unrestricted endpoints, and existing simple domain or numbered port filters. Other filters stay intact. Check the rule action and any remaining constraints in UniFi before changing scope.
- **Delete** requires a supported user-defined item. Disable active items and empty zones first. Type the exact name to confirm. TOD checks the revision again, checks network references and looks for zone and list references in policy, ACL and network inventories. These checks cannot detect every dependency. TOD never forces deletion. After submission, it verifies the item is absent. There is no undo.

If you see an unverified result, check UniFi Network before retrying. Controller versions and permissions can limit supported operations.

TOD re-reads the resource before issuing a full update and compares the result afterward. Avoid concurrent edits in UniFi Network. If verification fails, check the actual settings there before retrying. The audit log tracks requests and verification without recording setting values.

### Shared device navigation

In the standard view, **Overview**, **Health**, **Traffic** and **Alerts** are in the same place across vendors. Health only shows measured series. RouterOS configuration and remote access tools are specific to MikroTik. The Devices table shows a common Version column with separate board firmware where available. Use the UniFi filter for linked controller devices.

## Optional file-managed UniFi preview

The preview reads adopted devices and on-demand statistics through the local Network application. It compares addresses against the selected organization's TOD inventory. It never enrolls devices, changes polling, writes back to UniFi or falls back to Site Manager.

1. Open **Network → Integrations** on the local console and select **Create New API Key**. Look in the main sidebar first. Some Network versions place **Integrations** under **Settings → Control Plane**. Use a local Network key here. UniFi keys belong to the [Cloud Connector](#optional-unifi-cloud-connector). Check the API documentation for your installed version. This adapter expects the UniFi OS local HTTPS path `/proxy/network/integration/v1`. Use a dedicated key with the smallest available read permissions. Store the key alone in a protected file outside the repository, readable by the API process.
2. Use a trusted HTTPS hostname matching the console certificate. For a private issuer, supply its trusted CA certificate in PEM format. For a self-signed console, verify its SHA-256 fingerprint through a trusted channel before using its public PEM. Recheck the fingerprint and update the PEM when the console renews its certificate. Omit the CA option and JSON property when the system trust store suffices.
3. From the backend directory with the Python environment active, list the sites the key can read. This operator command is local and outputs site names and UUIDs. It does not register them.

```sh
python -m app.integrations.sites --origin https://console.example.net \
  --key-file /run/tod-integrations/north.key --ca-file /run/tod-integrations/ca.pem
```

4. Create a private JSON file outside the checkout. Replace the sample values below. Generate a unique, stable binding UUID for `id`, use the TOD organization UUID for `tenant_id` and the UniFi UUID from step 3 for `site_id`. Each entry maps one controller site to one organization. The server rejects duplicate binding IDs and repeated origin/site pairs. Labels appear in the site menu.

```json
[
  {
    "id": "7c8c66c9-90b5-4c13-a4d8-e232c3b365a6",
    "tenant_id": "00000000-0000-4000-8000-000000000001",
    "label": "North tower",
    "origin": "https://console.example.net",
    "site_id": "00000000-0000-4000-8000-000000000002",
    "key_file": "/run/tod-integrations/north.key",
    "ca_file": "/run/tod-integrations/ca.pem"
  }
]
```

5. Set `TOD_INTEGRATIONS_FILE` for the API process and restart it. Leave it empty to disable file bindings. UI connections remain active. The following Compose override assumes the API image already contains the 9.16 branch code and that the files exist on the host.

```yaml
services:
  api:
    environment:
      TOD_INTEGRATIONS_FILE: /run/tod-integrations/sites.json
    volumes:
      - /etc/tod/integrations:/run/tod-integrations:ro
```

   Test name resolution from inside the API container. A local name that works on your computer may be unavailable in Docker. If local DNS cannot resolve it, add a mapping under the same `api` service. Replace both example values with the certificate hostname and the controller’s stable LAN address. Recreate the API container after changing Compose settings. Keep the hostname in the HTTPS origin so TLS can verify it.

```yaml
services:
  api:
    extra_hosts:
      - "console.example.net:192.0.2.10"
```

6. As a tenant administrator or super administrator, open the organization's **Devices → Manage inventory → Integrations** dialog and select a site. Check model, firmware, IP and state against the controller. Expand a device for uptime, CPU, memory, uplink rates and last heartbeat. The retrieval time is when TOD asked for the reading. A dash means unavailable. Unknown device states remain unknown.
7. Check every same-IP suggestion against the actual site and device. Two sites can reuse addresses. TOD never joins records on an address alone. Refresh the preview to fetch a new page. Closing it ends the preview.

### Troubleshooting

- An empty site list means no bindings are configured for this organization. Check the API process environment and mount paths.
- For controller errors, check the key permissions, site ID, certificate chain, hostname and installed Network API version. Redirects are refused. The API process must reach the console directly.
- Only the selected site is queried. Statistics are requested individually when a row opens. Some models and controller versions may omit fields.

## Optional UniFi Cloud Connector

Use a [Site Manager API key](https://developer.ui.com/site-manager/v1.0.0/gettingstarted) and a console running [firmware 5.0.3 or newer](https://developer.ui.com/network/v10.6.102/getsiteoverviewpage). Select the correct host ID from the Site Manager API GET /v1/hosts response. The console ID and Network site UUID are different.

For both setup commands use `--origin https://api.ui.com --console-id HOST_ID` and omit `--ca-file`. For a file containing a line such as `example: KEY`, add `--key-label example`. A missing or repeated label fails closed. Prefer a dedicated key file. Never put keys in command arguments.

In the binding set `origin` to `https://api.ui.com`, add `console_id` and optionally `key_label`, and remove `ca_file`. Use a separate binding ID when switching sources. This explicitly sends API requests through Ubiquiti. No automatic cloud fallback or browser session is used. Do not bind the same site through both routes.

## Monitor a site

Before enabling collection, run the read-only comparison from the backend directory. Use the same origin, key and optional CA as above. This prints counts only and makes no database writes.

```sh
python -m app.integrations.verify --origin https://console.example.net \
  --key-file /run/tod-integrations/north.key --site-id 00000000-0000-4000-8000-000000000002
```

For a private certificate, use the DNS name on the certificate and pass `--ca-file /run/tod-integrations/ca.pem` with a trusted issuer or verified self-signed certificate. Resolve that name from the API container. Use a separate read-only Network key for direct access. Run verification before changing a working Site Manager binding.

Read the verification counts together. `statistics` counts devices with a successful statistics response. `traffic` counts those with both RX and TX uplink rates, including measured zeroes. `uplinks` counts reported parent relationships. A mesh AP can report its parent and wireless clients while omitting both rates. `partial` counts devices with collection gaps such as a failed statistics request or unreadable interface details. It can be zero even when optional rates are absent. Check [supplemental SNMP interfaces](#unifi-ports-and-radios) for separately measured traffic.

Verification reads every connected-client page. Compare the total, wired and wireless counts with UniFi at the same time. Teleport VPN sessions can lack a device ID. The Wireless page includes them in the total and shows connections outside wired and wireless as **other**. Wireless uses controller-reported associations. If a client list changes during pagination or a wired or wireless record lacks an ID, TOD marks the count unavailable until a complete poll succeeds.

Add `"monitor": true` to the approved site binding. The API checks the file every five minutes and retains seven days of observations. **Monitoring** shows the last complete inventory, uplink parents, status, missing data, CPU and memory percentages, RX and TX rates in bits per second, and per-device reports. The chart window grows from 15 minutes to 24 hours as samples accumulate. A missing value leaves a gap. Zero is a measured value. The topology section lists parent → child connections reported by the controller. The time on each observation is the start of collection. Duplicate workers share a five-minute scheduling slot. A failed refresh leaves the previous snapshot marked stale. **Inventory** includes on-demand radio retries when available. **Clients** reads a live page without storing client identities. Sites over 5,000 devices or taking longer than 270 seconds per cycle need a different polling budget.

For confirmed links on **Network Topology**, map both the parent and child to existing SNMP devices. The map uses the most recent controller snapshot for mapped devices and skips shared-subnet guesses for them. Allow up to five minutes for the topology cache to refresh. SNMP records do not receive RouterOS neighbor commands.

For optional Active Alerts, add `"snmp_links": {"UNIFI_DEVICE_UUID": "TOD_SNMP_DEVICE_UUID"}` to the binding after confirming both identities. Copy IDs from the [inventory API](sdk.md#administrative-api). Only existing SNMP devices in the same organization qualify. Explicit offline fires once. Online resolves it. Unknown, missing and failed polls leave existing alerts alone. Review open alerts before unlinking. Disable monitoring by removing the flag. Keep binding IDs unique and never reuse them for a different controller.

For controller-only devices, set `"project_status": true` alongside `monitor` and `snmp_links`. This updates the mapped device’s status, model, firmware, CPU, memory and uptime from UniFi. Only online observations advance last contact. Ordinary SNMP profiles retain control of device status. A supplemental port profile with inline credentials leaves status with UniFi. If the controller stops responding, check **Monitoring coverage** for stale data. The list retains the last known status.

File-managed preview records remain separate until explicitly linked. Linked history feeds graphs and reports. For wizard-managed inventory, explicit device transitions enter the ordinary offline and recovery workflow. CPU, memory and uplink samples feed matching threshold rules. An unavailable controller or unknown device state does not count as a device outage.

### Local verification

From `backend/` run `python -m pytest tests/unit/test_integrations.py tests/unit/test_key_routes.py`. From `frontend/` run `npm test -- IntegrationPreview` and `npm run build`. These tests use synthetic controller responses. Before enabling real polling, compare two sites with overlapping addresses and verify device counts, online state and units against a physical console.

### Reference

See Ubiquiti's [local API guide](https://help.ui.com/hc/en-us/articles/30076656117655-Getting-Started-with-the-Official-UniFi-API), [site list](https://developer.ui.com/network/v10.5.67/getsiteoverviewpage), [adopted devices](https://developer.ui.com/network/v10.6.102/getadopteddeviceoverviewpage) and [latest statistics](https://developer.ui.com/network/v10.6.102/getadopteddevicelateststatistics). The default adapter uses the direct console connection. The example URLs in Ubiquiti's developer portal may use their cloud connector.

## UniFi ports and radios

Open **Devices → device → Device details → Traffic** or expand **Ports and radios** on its **Traffic** card. The latest controller report shows available port numbers, connectors, link state, negotiated and maximum speeds, PoE, radio bands, channels, widths and TX retries. These details use the latest poll even when the chart shows an older interval. Reports older than eleven minutes are marked stale.

Traffic uses the available width. Compare interfaces side by side on wide screens or select one interface for a full-width graph.

The controller can omit physical ports on access points. TOD leaves missing readings blank and does not infer WAN or LAN roles from port numbers. The uplink graph shows measured traffic. Link speed describes capacity and cannot be used to calculate per-port throughput.

### File-managed interface graphs

Use the router’s reachable LAN address on the existing TOD SNMP device. Assign read-only inline SNMP credentials and a tenant profile with the following `profile_data` using `POST /api/tenants/{tenant_id}/snmp-profiles`. Confirm the interface names against the router before using this example. Keep `monitor`, `project_status` and the explicit `snmp_links` mapping enabled on the file binding.

```json
{"name":"UDR7 ports","profile_data":{"version":1,"supplemental_ports":{"eth0":1,"eth1":2,"eth2":3,"eth3":4,"eth4":5},"poll_groups":{}}}
```

Positive numbers refer to verified controller port numbers. Use zero for every unmapped interface, for example `"supplemental_ports":{"wlan0":0,"eth0":0}`. An optional `interface_labels` object maps raw names to display labels. Each poll resolves IF-MIB names again and reads the inbound and outbound octet counters. Allow at least two readings to calculate rates. Choose **Graph** beside a port to filter its RX and TX series. Missing or ambiguous names and incomplete counter pairs produce no sample. A quiet port can report zero. The UniFi uplink series can overlap a physical port. Avoid adding it to the port totals.

The [9.16 API key index](api-key-routes.md) lists the interface details endpoint under `devices:read`.

## Reading the fleet pages

- **Device health** averages per-core SNMP processor loads when the generic profile receives no scalar CPU value. An unavailable reading leaves a gap.
- **Traffic** plots receive and transmit rates for each interface. The MikroTik rates come from byte counter differences. UniFi reports uplink rates directly. Missing readings appear as gaps. Select a hostname for interface and health history.
- **Wireless** counts all measured wireless clients for the selected organization, including clients on healthy APs. The UniFi site card separates wireless and wired clients. Only aggregate counts are retained. Signal quality can be unavailable even when client counts are known.
- **Fleet Health → Monitoring coverage** includes linked UniFi statistics. Controller contact by itself does not qualify. The default threshold is ten minutes for five-minute polling.
- **Topology** uses enabled WireGuard targets and explicit upstream relationships. These show a routing or monitoring path. Only neighbor data can establish a physical port relationship.
- **System Health** uses native TOD charts backed by Prometheus. An available scrape target can omit individual metrics.
