# TOD - The Other Dude: User Guide

> Much of this guide was written for 9.16 and earlier. The sidebar is described as version 10 shows it. The rest has not been checked again against version 10.

Fleet management platform for MikroTik RouterOS devices.

---

## 10.0.1

[Follow the illustrated walkthrough](9.15/screenshots.md) to review a device list, import maps from The Dude, monitor downstream devices over WireGuard and forecast capacity. The [setup guide](9.15/README.md) covers local conversion, optional RKS search and SSH key access to the terminal.

## Getting Started

### First Login

1. Navigate to the portal URL provided by your administrator.
2. Log in with the admin credentials created during initial deployment.
3. Enroll in **Secret Key** sign-in. Use the password-only option for an eligible account awaiting enrollment or after recovery. Always use HTTPS.
4. **Save your Emergency Kit PDF immediately.** This PDF contains your Secret Key, which you will need to log in from any new browser or device. Without it, you cannot recover access.
5. Complete the **Setup Wizard** to create your first organization and add your first device.

### Setup Wizard

The Setup Wizard launches automatically for first-time super_admin users. It walks through three steps:

- **Step 1 -- Create Organization**: Enter a name for your tenant (organization). This is the top-level container for all your devices, users, and configuration.
- **Step 2 -- Add Device**: Enter the IP address, API port (default 8729 for TLS — this is the RouterOS API-SSL service, which must be enabled on the device under IP > Services), and RouterOS credentials for your first device. The portal will attempt to connect and verify the device.
- **Step 3 -- Verify & Complete**: The portal polls the device to confirm connectivity. Once verified, you are taken to the dashboard.

You can always add more organizations and devices later from the sidebar.

---

## Navigation

TOD uses a collapsible sidebar organized into task-based sections. Press `[` to toggle the sidebar between expanded and collapsed views. On mobile, the sidebar opens as an overlay.

The sidebar footer contains the connection status indicator, logout button, and UI scale selector. For super_admin users, the tenant selector is in the sidebar header.

### System Health (9.15)

Sign in as a system administrator and choose **System Health** in the sidebar. Both Beacon and Sonar show the whole installation regardless of the selected organization. If monitoring is off, [enable Prometheus](DEPLOYMENT.md#monitoring-optional).

- **WireGuard tunnels** under Infrastructure shows handshake age, peer state and recovery attempts for enabled peers, even when Prometheus is off. See [reconnection and offline alerts](9.15/README.md#wireguard-recovery-in-9153).
- **Infrastructure** shows whether Prometheus can scrape the API and poller. A successful scrape alone does not confirm database or router connectivity.
- **API overview** covers request rates, response times and errors. The status and endpoint tables always show the last hour.
- **Poller status** covers device count, poll outcomes, duration, connection errors, NATS publications and Redis locks. Success counts successful attempts divided by successes plus errors. Skipped polls are excluded. An idle window has no percentage.

Choose one hour, six hours, one day or seven days. The page refreshes every 30 seconds while visible. Choose **Refresh** to update immediately. A dash means the current sample is missing. A failed query is reported separately from a down target.

### Operations workspace

Use the header to move between three views of a device. Choose an organization in the sidebar first if you administer multiple organizations. Use the device selector to change devices. The logo returns to Overview. On a phone, use the top-left menu button to open the sidebar.

- **Line map** shows discovered links. Select a node or device name to inspect its address, most recent contact and last recorded CPU and memory. Double-click a node to open device details. The subnet control reveals inferred links between devices sharing a subnet. The topology can be cached for five minutes. The fleet list refreshes every 30 seconds. **Needs review** lists devices whose status is anything other than online.
- **Shift log** shows up to 50 recent alerts for the selected device. Select an alert, edit the draft and choose **Copy handoff**. Editing the draft leaves the alert unchanged. Copy before switching alerts, devices or views. The draft exists only in the current view and is never sent to another operator automatically.
- **Scope** shows CPU and memory alongside receive and transmit rates for one interface. Choose 1, 6 or 24 hours. Hover over either chart to align readings. Gaps mean no measurement was recorded. Use **Refresh** to advance the end time.

The sidebar has three groups. Some entries are shown only to some people or some fleets.

### Monitor

| Item | Description | Who sees it |
|------|-------------|-------------|
| **Overview** | Overview of your fleet with device status cards, active alerts, metrics sparklines, and "APs Needing Attention" wireless health card. The landing page after login. | Everyone |
| **Devices** | Fleet table with search, sort, and filter. Click any device row to open its detail page. | Everyone |
| **Sites** | Tower and site management -- organize devices by physical location with sectors, health monitoring, wireless links, and site-scoped alerts. | Everyone. A super admin chooses an organization in the header first. |
| **Alerts** | Live alert feed with filtering by severity (info, warning, critical) and acknowledgment actions. | Everyone |
| **Incidents** | Alerts that belong to one event, with what changed and what helped before. See [Work through an incident](10/incidents.md). | Everyone |
| **Alert rules** | Define threshold-based alert rules on device metrics with configurable severity and notification channels. | Everyone |
| **Maintenance** | Schedule maintenance windows to suppress alerts during planned work. | Everyone |
| **Checks** | Service checks and their latest results. | Everyone |
| **Traffic** | Traffic charts for devices across the fleet. | Everyone |
| **Wireless** | Connected clients, weak radios, and every AP-to-CPE link with its signal, CCQ, rates and state. | Everyone |
| **Topology** | Links between devices. Called Network before version 10. | Everyone |
| **Map** | Geographic fleet map with status-colored markers and automatic clustering. Devices with coordinates appear on the map; clusters reflect aggregate health (green = all online, red = all offline, amber = mixed). | Everyone |
| **Fleet health** | Backup health, monitoring coverage and configuration drift. | Organization administrators and super admins |

### Manage

Entries that work for RouterOS devices only carry a small **RouterOS** label.

| Item | Description | Who sees it |
|------|-------------|-------------|
| **Configuration** | Browse and edit RouterOS configuration paths in real-time. Select a device from the header dropdown. Called Config Editor before version 10. | A fleet that is empty or has MikroTik or UniFi devices |
| **Templates** | Create and manage reusable configuration templates. | A fleet that is empty or has MikroTik devices |
| **Bulk commands** | Execute RouterOS CLI commands across selected devices in bulk. | A fleet that is empty or has MikroTik devices |
| **Certificates** | Internal Certificate Authority management -- generate, deploy, and rotate TLS certificates for your devices. | Everyone |
| **VPN** | WireGuard tunnels that bring routers to TOD: turn the VPN on, add routers, get their setup commands and see which are connected. | Everyone |
| **Firmware** | Check for RouterOS updates and schedule firmware upgrades across your fleet. | A fleet that is empty or has MikroTik devices |

### Administer

| Item | Description | Who sees it |
|------|-------------|-------------|
| **Connected services** | Connect Proxmox VE or UniFi, enroll remote pollers, and see whether logs, traps and flows arrive. Called Integrations before version 10. | Organization administrators and super admins |
| **Organizations** | Create, rename and delete organizations, and open one to reach its devices, sites and users. Users in one organization cannot see another's devices or data. | Organization administrators and super admins |
| **Users & access** | The users of your own organization. Called Users before version 10. | Administrators whose account belongs to an organization |
| **Settings** | Your account, password and data. Administrators also find device credentials, SNMP collection templates and TOD API keys here. | Everyone |
| **System health** | The state of the API, the poller and WireGuard tunnels. **Checks & diagnostics** lists what to look at before an upgrade, trouble first. | Super admins |
| **Audit log** | Immutable, append-only log of all operations -- configuration changes, logins, user management, and admin actions. | Operators and administrators |
| **Transparency** | Each time a device credential was used. | Organization administrators and super admins |
| **Reports** | Download inventory, metrics, alert history and change logs as PDF or CSV. | Operators and administrators |

---

## Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Cmd+K` / `Ctrl+K` | Open command palette for quick navigation and actions |
| `[` | Toggle sidebar collapsed/expanded |
| `?` | Show keyboard shortcut help dialog |
| `g d` | Go to Dashboard |
| `g f` | Go to Firmware |
| `g t` | Go to Topology |
| `g a` | Go to Alerts |

The command palette (`Cmd+K`) provides fuzzy search across all pages, devices, and common actions. It is accessible in both dark and light themes.

---

## Device Management

### Adding Devices

There are several ways to add devices to your fleet:

1. **Setup Wizard** -- automatically offered on first login.
2. **Fleet Table** -- click the "Add Device" button from the Devices page.
3. **Subnet Scanner** -- enter a network range (e.g., `192.0.2.0/24` covers all addresses from .0 to .255) to auto-discover MikroTik devices on the network.

When adding a device, provide:

- **IP Address** -- the management IP of the RouterOS device.
- **API Port** -- default is 8729 (TLS). Ensure the API-SSL service is enabled on your router (RouterOS: IP > Services > api-ssl).
- **Credentials** -- username and password for the device. Credentials are encrypted at rest with AES-256-GCM.

Quick Add defaults to automatic TLS. It can accept an unverified certificate. Plain API sends credentials without encryption and requires explicit selection. See [connection modes and CA verification](CONFIGURATION.md#quick-add-connection-mode).

### Device Detail Page

Select a device to open its page. The tabs are:

| Tab | Description |
|-----|-------------|
| **Overview** | Processor, memory, storage and temperature over time, interfaces now and what changed in the configuration. |
| **Health** | The same readings in detail. |
| **Traffic** | Graphs for each network interface. |
| **Alerts** | Alerts of this device. |
| **Details** | Hardware, versions, site and sector, groups, tags, polling and connection security. |
| **Wireless** and **Stations** | Radios and who is connected to them. Routers only. |
| **Logs** | Events the device sent to TOD and, for a router, its own log. |
| **Configure** | Change the router's settings. See [Configure a router](#configure-a-router). Routers only. |

### Configure a router

**Configure** opens on a page of settings. There are three ways in:

- **Find a setting.** Type a word such as `vlan`, `pppoe` or `speed limit`. Enter opens the first match.
- **Common jobs.** Seven guided pages that ask only for what the job needs: the internet connection, the local network, WiFi, forwarding a port, basic protection, name servers, and the router's name, time and restart.
- **Everything on this router.** Each subject on a page of its own. **All settings** leads back.

A change is kept on the page until you send it. A bar at the bottom counts the changes not sent yet. **Review and send** lists them in words and as RouterOS commands, in the order they will run. **Discard** drops them. Leaving the page with unsent changes asks first.

**TOD does not undo these changes by itself.** They go to the router one after another over its API. The review warns when a change can cut the path TOD uses to reach the router. Have another way in before you send one. For anything a page does not offer, use **WinBox** at the top of the page.

### Config Editor

**Configuration** under **Changes**, called Config Editor before version 10, provides direct access to RouterOS configuration paths (e.g., `/ip/address`, `/ip/firewall/filter`, `/interface/bridge`).

- Select a device from the header dropdown.
- Navigate the configuration tree to browse, add, edit, or delete entries.
- TOD shows each change and asks before it sends it.

**Nothing here is rolled back by itself.** The editor applies changes directly over the RouterOS API.

TOD asks for every value a template uses, written as `{{ dns }}`. It refuses to push a template with a value missing, and names the value. If a value may be left out, write `{{ note | default('') }}`.

Template push uses RouterOS Safe Mode. TOD refuses imports estimated above 100 actions. It requires RouterOS to confirm the import and checks a new management connection before committing. If the router cannot be reached after the push, it undoes the push by itself, without a reboot, within two and a half minutes. TOD then waits for it. The push shows as reverted once the router answers again, and as failed if it does not. Check routing and other services separately.

**Restore reboots the router and replaces its whole configuration.** RouterOS cannot import an export on top of a running configuration, so TOD resets the router and runs the selected export on the empty configuration. The router is offline for about a minute. Before it starts, TOD checks that the export configures the address it connects to, a route back, the SSH and API services and certificates the router still has; if not, it refuses and changes nothing. Users, passwords and certificates stay as they are now. Passwords and keys that RouterOS leaves out of an export (Wi-Fi, PPP, IPsec, SNMP and similar) are not restored and must be entered again. If the export fails to load, the router returns to the configuration it had and reboots a second time. Preview and Restore support older plaintext revisions too.

The web interface runs the restore in the background. Keep the dialog open to see progress. If the connection drops, inspect the router and operation history before retrying. TOD refuses a restore if IPv4 or IPv6 firewall sections, bridge filters, bridge NAT or interface lists differ from the live export. This comparison cannot guarantee connectivity. Keep independent console access and a verified recovery backup.

**Firmware** offers each router the latest release of its own channel and major version. A router ahead of its channel is marked so and offered nothing. Choose the routers, then start now, at a set time or with a maintenance window. TOD backs up each router before it upgrades it, takes several routers one at a time and pauses the rest if one fails. Open a line under **Recent upgrades** to cancel, pause, resume, stop or try again. The audit log records each of these.

**Certificates** let TOD verify that it is talking to your router. An administrator creates the certificate authority once, then installs a certificate on each router. The list shows which certificates are close to expiring or have expired. Renewing installs a new one and retires the old one only when the new one is in place.

**Bulk commands** run one command on up to 200 routers, after a review where you type the number of routers to confirm. "Done" means the router accepted the command; TOD does not check what it changed. If a router refuses, **See why** shows its reason and the run pauses. Put a value that contains spaces in double quotes. Bulk commands have no automatic rollback.

**Rollback** (the banner after a recent push, and the automatic rollback when a device goes offline after a template push) loads the binary backup TOD saved on the router before that push. It also reboots the router. If that file is no longer on the router, the rollback is refused, a critical alert is raised and nothing is changed; restore a backup from history instead. A checkpoint is not a rollback point. Rehearse recovery on an isolated router first.

---

## Monitoring & Alerts

### Alert Rules

Create threshold-based rules that fire when device metrics cross defined boundaries:

- Select the metric to monitor (CPU, memory, disk, interface traffic, wireless signal, wireless link quality, uptime, etc.).
- Set the threshold value and comparison operator.
- Choose severity: **info**, **warning**, or **critical**.
- Choose the channels to tell. The list shows whom each rule tells. A rule with no channel shows its alerts in TOD only.

The default **Device Offline** rule has nothing to set but its name and its channels. With no channel chosen it tells every channel. The default rules can be turned off, not deleted.

### Notification Channels

Ask the operator to [approve each destination](DEPLOYMENT.md#trust-settings-for-the-9124-security-patch) for your organization. Test each channel after an upgrade, including existing webhook and SMTP channels. **Test** gives the server's answer beside the channel. When you edit an email channel, leave the password empty to keep the saved one. The audit log records who added, changed or deleted a channel, without its address or password.

Alerts can be delivered through multiple channels:

| Channel | Description |
|---------|-------------|
| **Email** | SMTP-based email notifications. Configure server, port, and recipients. |
| **Webhook** | HTTP POST to any URL with a JSON payload containing alert details. |
| **Slack** | Slack incoming webhook with Block Kit formatting for rich alert messages. |

Default wireless alert rules (Signal Degraded at -75 dBm (a level where connection quality noticeably degrades), CCQ Low at 50% (indicating a poor or congested wireless link)) are automatically created when a new tenant is added.

### Maintenance Windows

Schedule maintenance periods to suppress alerts during planned work:

- Define start and end times.
- Apply to specific devices or fleet-wide.
- Alerts generated during the window are recorded but do not trigger notifications.
- Each window happens once. Choose **End now** to finish one early.
- The audit log records who created, changed or deleted a window.

---

## Reports

Open Reports and select a report for the current organization. Device Inventory always shows the current fleet. For other reports, choose a start and end date.

| Report | Content |
|--------|---------|
| **Device Inventory** | A snapshot of the selected organization’s devices and their current status. |
| **Metrics Summary** | Resource usage by device over the selected dates. |
| **Alert History** | Alerts and their severity, start time and resolution. |
| **Change Log** | Recorded management actions from the organization’s audit log. |

Select PDF for a printable report or CSV for a spreadsheet, then use the download button. Both dates are inclusive and use UTC. To review one day, use the same date in both fields.

The **Audit log** can be narrowed by action, by part of a person's email and by day. Open an entry for its details. **Transparency** lists each time TOD used the sign-in of a device. It keeps each use for 90 days, and after that how often each device's sign-in was used on each day. A use that names a person is kept in full. An export of either holds what the filters show, up to the newest 50,000 entries. Choose dates to reach older ones. Days on these two pages follow your browser's time zone.

---

## Security

**Remember this device** saves a password-encrypted copy of the Secret Key in this browser. It defaults off on new devices. Sign in once on each previously enrolled browser to update older saved keys. Use **Settings → Password → Forget this device** to remove a saved key. Keep your Emergency Kit offline.

Every 30 seconds the scheduler checks for outstanding SSH host key changes reported by the API or poller. A mismatch raises a critical ssh_host_key_changed alert through the tenant’s notification channels. It resolves after the pinned key returns or an operator accepts the verified replacement. Always compare the fingerprint through a trusted independent channel.

TOD pins each router's SSH host key the first time it connects, and backups, restores, pushes, upgrades and the terminal all check it. A changed key stops the job before any login is sent, and the device page shows **SSH host key changed** with the fingerprint the router presented next to the pinned one. If the key was regenerated on purpose, compare that fingerprint with the router and choose **Accept new host key** (operator role); TOD then pins exactly that key. If nobody changed it, do not accept: something else may be answering on the router's address.

### Zero-Knowledge Architecture

TOD uses a 1Password-style hybrid zero-knowledge model:

- **SRP-6a authentication** -- your password never leaves the browser. The server verifies a cryptographic proof without knowing the password.
- **Secret Key** -- a 128-bit key in `A3-XXXXXX` format, generated during enrollment. Combined with your password for two-secret key derivation (2SKD).
- **Emergency Kit** -- a downloadable PDF containing your Secret Key. Store it securely offline; you need it to log in from new browsers.
- **Envelope encryption** -- configuration backups and audit logs are encrypted at rest, with each organization getting its own encryption key managed by the built-in key management service.

### Roles and Permissions

| Role | Capabilities |
|------|-------------|
| **Super admin** | Everything, in every organization. Creates organizations and manages system settings. |
| **Administrator** | Everything in one organization, its users included. Cannot change a super admin. |
| **Operator** | Views devices, changes configuration and handles alerts. Cannot manage users. |
| **Viewer** | Sees devices, alerts and reports. Changes nothing. |

**Users & access** lists who can sign in. **Edit** changes a name or role. A changed role signs the person out, and they sign in again with the new access. **Deactivate** signs someone out at once and keeps the account, and **Reactivate** brings it back. Nobody can change their own role or deactivate themselves: ask another administrator. TOD sends no email when you add someone, so give them the first password yourself.

Added users, changed roles, deactivated and reactivated accounts, and new, changed and deleted organizations are in the audit log. Deleting an organization deletes its own audit log. The entry that says it was deleted is kept with the installation.

### SNMP collection templates

**Settings → SNMP collection templates** lists what TOD collects from each kind of SNMP device. A built-in one cannot be changed: **Copy** it and change the copy. **Edit** changes one of yours for every device that uses it. Add a value by its OID, or choose from a vendor's MIB file. Tables, such as interfaces, are kept and cannot be changed on this page. One that devices use cannot be deleted. Changes are in the audit log.

Before version 10 the editor opened without what the template collected, and saving it removed all of it. If a template you once edited collects nothing, add its values again or copy a built-in one.

### Credential Storage

Device credentials (RouterOS username/password) are encrypted at rest and only decrypted in memory when the poller connects to the device.

---

## Theme & UI Scale

Choose **Beacon** (sun) for light mode or **Sonar** (moon) for dark mode on the sign-in page or in the header. The initial mode follows your system preference. Your choice is saved in this browser. The public website and the installed portal remember their settings separately.

A **UI scale selector** is available in the sidebar footer with three options: 100%, 110%, and 125%. This adjusts the base font size and layout density across the entire interface. Your preference is saved per browser.

---

## Tower & Site Management

Sites represent physical locations in your network -- towers, rooftops, equipment rooms, or any place where you deploy devices. Sectors let you subdivide a site by antenna direction. Together they give you a structured view of your wireless infrastructure.

### Creating a Site

1. Open **Network**, then **Sites**. A super admin chooses the organization in the header first.
2. Click **New site**.
3. Fill in the site details:
   - **Name** (required) -- a descriptive label for the location (e.g., "North Ridge Tower").
   - **Address** -- street address or landmark description.
   - **Latitude / Longitude** -- GPS coordinates. Devices at this site inherit these coordinates on the fleet map.
   - **Elevation** -- tower or rooftop height in meters.
   - **Notes** -- free-text field for internal reference.
4. Click **Save**.

The list shows how many devices are online at each site and any alerts. Search by name or address, or put trouble first. Open a site to see its devices or to edit it. An administrator can delete it from the edit form.

### Site Detail Page

The top of the page says how many devices are online, how many alerts are active and where the site is. Four tabs provide deeper views:

| Tab | Description |
|-----|-------------|
| **Devices** | Every device at the site, offline ones first, with CPU, memory and uptime. Choose a name to open the device. |
| **Sectors** | Sector-based view of devices and their connected CPE clients. Shows per-sector aggregate stats (client count, average signal, link count). |
| **Links** | Table of all wireless links at the site, grouped by AP, with signal strength, CCQ, TX/RX rates, link state, and expandable signal history charts. |
| **Alerts** | Site-scoped alert rules and alert event history. Create and manage rules that apply to this specific site or sector. |

### Creating Sectors

Sectors organize access points within a site by antenna direction (e.g., "North 0-120" or "South Sector"). To create a sector:

1. Open a site detail page and switch to the **Sectors** tab.
2. Click **New sector**.
3. Enter:
   - **Name** (required) -- a label for the sector direction (e.g., "North Sector").
   - **Azimuth** -- compass bearing in degrees (0-360) representing the antenna direction. 0 is north, 90 is east, 180 is south, 270 is west.
   - **Description** -- optional notes about the sector.
4. Click **Save**.

Each sector shows its direction, how many clients are connected and their average signal. Its devices follow, each with its clients.

### Assigning Devices to Sites and Sectors

Assign devices to a site from **Devices**, where you can select several, or from the device page. If the site has sectors, the device page offers **Sector** below **Site**. Moving a device to another site takes it out of its sector. You can also assign sectors for the whole site at once:

1. Open the site detail page and switch to the **Sectors** tab.
2. Each device row has a sector assignment dropdown on the right.
3. Select a sector from the dropdown to assign the device, or select **No sector** to take it out.

Devices that belong to a site but have no sector assignment appear under **Not in a sector** at the bottom of the Sectors tab.

---

## Wireless Links

TOD automatically discovers wireless connections between access points (APs) and client premise equipment (CPEs) in your fleet. When the poller detects a registration table entry on an AP that matches a CPE device in your fleet, it creates a wireless link record.

### Link States

Each wireless link has a state that reflects its current health:

| State | Meaning |
|-------|---------|
| **Discovered** | A new AP-CPE connection has been detected for the first time. |
| **Active** | The link is up with recent poll data confirming connectivity. |
| **Degraded** | The link is connected but signal or quality metrics have dropped below healthy thresholds. |
| **Down** | The link has not been seen in recent polls -- the CPE is likely disconnected. |
| **Stale** | The link has not been seen for an extended period. The connection may no longer exist. |

Link states transition automatically based on poll results and missed-poll counters.

### Viewing Wireless Links

**Wireless** starts with how many clients are connected and the weakest average signal. **Needs attention** lists up to 10 radios with a weak signal, a low CCQ or no clients when they had some in the past day. The links come next, then the UniFi access points.

There are two ways to view wireless links:

- **Fleet-wide**: Open **Network**, then **Wireless**. This shows every link in your organization. Search by client or access point, or choose a state.
- **Per-site**: Open a site detail page and switch to the **Links** tab. This shows only the links associated with devices assigned to that site.

Both views group links by AP device. Each CPE row shows signal strength (dBm), CCQ percentage, TX/RX data rates, link state, and time since last seen.

### Wireless monitoring states

**Wireless** keeps radio cards and client-count charts for zero-client readings. It says "No wireless clients connected" only when every latest radio reading reports zero. Empty telemetry says "No wireless monitoring data available yet". A failed request shows a loading error. Missing telemetry does not establish that a device has no radios or clients. If no readings arrive, check that the running poller is updated and inspect its wireless collection errors.

### Signal History

Open the arrow beside a client to see its signal history. The chart shows signal strength over time with three lines:

- **Average signal** (solid blue) -- the primary trend line.
- **Min / Max signal** (dashed) -- the range boundaries.

The background is color-banded: green for strong signal (above -65 dBm), yellow for moderate (-65 to -75 dBm), and red for weak (below -75 dBm).

Use the time range selector in the chart header to switch between **24h**, **7d**, and **30d** views. This helps you spot intermittent degradation, seasonal patterns, or gradual signal drift that might not be obvious from a single snapshot.

---

## Site Alerts

Site alert rules let you define thresholds for a whole site, rather than individual devices. Use them for trouble that spans a tower. Their alerts show on the site and are not sent to notification channels.

### Creating a Site Alert Rule

1. Open the site detail page and switch to the **Alerts** tab.
2. Under **Rules for this site**, choose **New rule** and name it.
3. Choose what to watch for: the share of devices offline, or the number of devices offline.
4. Enter the threshold. The rule fires above that number, not at it.
5. Choose **Save**.

TOD checks site rules every 5 minutes by default. An alert seen once says so, and the next check confirms it. It resolves by itself when the condition ends. An operator can also resolve it by hand. Rules for a sector's signal or lost clients can be made through the API and are listed here.

---

## Fleet Map

The fleet map provides a geographic view of all devices that have coordinates assigned. A device with no position of its own stands where its site does.

- Open **Network**, then **Map**.
- Devices appear as color-coded markers: **green** for online, **red** for offline.
- When devices are geographically close, they automatically cluster into numbered circles. Cluster color reflects aggregate health: green if all devices in the cluster are online, red if all are offline, and amber if mixed.
- Click a cluster to zoom in and see individual markers. Click a device marker to see its status summary and link to its detail page.
- Super admins choose an organization in the header, or see every one.
- The map opens fitted to your devices. The page says how many have no position yet.

---

## Tips

- Use the **command palette** (`Cmd+K`) for the fastest way to navigate. It searches pages, devices, and actions.
- The **Audit Trail** is immutable -- every configuration change, login, and admin action is recorded and cannot be deleted.
- **Safe Mode** covers template pushes. History restore resets and reboots the router. Direct config-editor changes bypass it. Arrange independent management access before making a risky change.
- **TOD API keys** (prefixed `mktp_`) provide scoped programmatic access within one organization. See [AI Agent Access](API.md#ai-agent-access).
- The **Topology** view automatically arranges devices for readability. Devices with no known link stand apart, under the IPv4 /24 range they share. Sharing a range does not prove a link.

---

*TOD -- The Other Dude is not affiliated with or endorsed by MikroTik (SIA Mikrotikls).*

## Fleet health

Choose an organization, then open **Fleet health** from the gear as an administrator. Each tab shows how many devices need a look. The page refreshes every minute. If a refresh fails it says why and keeps the last answer. Lists draw 50 devices: type part of a name to find another.

### Backup health

RouterOS devices use the device schedule, then the organization default, then 02:00 UTC daily. A missing first backup, disabled schedule, failure after the latest success, and a missed due time have separate indicators. Allow 15 minutes after the scheduled time. A successful manual backup counts toward coverage. Failure timestamps begin after migration 045. SNMP-only devices are excluded.

**Check files** asks OpenBao to decrypt the latest Git export and binary. Both must be nonempty. The browser receives only the result. The check applies to that revision and does not establish that the files can restore a router. Rehearse restores on isolated hardware.

### Monitoring coverage

Set the age limit above the normal poll interval. Check last contact, the latest health, interface or custom SNMP sample in the last 24 hours and open per-device delivery gaps. A reachable device with stale metrics may need a profile or collection fix. A status-only profile might have no samples by design.

### Configuration drift

Review a device's latest normalized configuration in its history before approving a baseline. Approval records the snapshot hash and time. Later snapshots are compared with that approved hash. A difference warrants review and does not prove unauthorized access. An unchanged configuration may retain an older snapshot timestamp. Approval never writes to a router.

### Incidents and dependencies

Assign an upstream device only when its failure can interrupt the downstream device. Remove an assignment when the path changes. The system rejects loops and cross-organization links. Active offline alerts on confirmed paths within five minutes of each other form a probable incident. Inferred neighbors and shared subnets do not establish dependency. The original alerts remain available. Open the timeline for individual devices or grouped incidents to compare alerts, recoveries, backups, configuration changes, monitoring gaps and firmware activity. It includes the newest 200 records from the past 30 days.
