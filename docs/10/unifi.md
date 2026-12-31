# Connect UniFi

Connect a site to see its controller inventory. Then choose which devices to add to TOD. You can enable SNMP later for interface graphs.

1. Sign in as a super admin over HTTPS or a secure localhost tunnel. Select the destination organization and open **Connected services → Connect UniFi**. For a site already in TOD, use **Change connection** below.
2. Choose how TOD should reach your controller. Select **Test and list sites** to check access without saving.
   - **Local Network** connects directly over HTTPS on port 443. Enter the controller’s private LAN IPv4 address and a dedicated local key from **UniFi Network → Integrations**. If the certificate names a hostname instead of the IP, enter that name as well. TOD connects to the IP and verifies the certificate against the name. No Docker DNS change is needed. For a private CA or self-signed console, upload the trusted public PEM after independently confirming its fingerprint. Never upload a private key. Use **Change connection** to replace a renewed self-signed certificate.
   - **Site Manager** uses the console ID and a dedicated Site Manager key. TOD sends requests to Ubiquiti at `api.ui.com`. Choose the least access needed for monitoring.
3. Check the site name and choose **Connect site**. TOD rechecks access and stores the key using the tenant’s OpenBao Transit key. Open **Inventory** immediately or allow five minutes for **Monitoring** to populate.
4. In **Choose devices to monitor**, select devices individually or select the current page (up to 25). Choose **Add to Devices**. TOD verifies the selection with UniFi and adds the batch in one transaction. It skips unavailable checkboxes and refuses conflicts without overwriting existing devices. **Open device** takes you to the linked record. A UniFi device needs no SNMP credentials for controller monitoring.
5. For an SNMP-capable device, select **Optional SNMP setup** for per-port graphs. You can also return to **SNMP interfaces** later.

**Manage site → Connection settings → Disconnect site** removes the saved connection and key. Existing observations age out after seven days. Revoke the key where you created it if it is no longer needed. File-managed sites remain under server control. A site can only be connected once per console.

If you stop after connecting the site, its devices remain in **Connected services**. Return there to finish enrollment.

## Change connection without losing history

On the managed site’s row, choose **Manage site → Connection settings → Change connection**. Select the destination mode and enter its credentials. Test the connection and review the matched devices. TOD requires the original Network site ID and every linked device ID. If the controller reports a different site or is missing a device, cancel and check its inventory and key permissions.

**Save connection** rechecks the links and replaces the encrypted key in place. Site and device IDs, SNMP collection templates and existing history stay in place under their normal retention rules. There is no automatic fallback. Check **Connected services** after the next five-minute poll and open **SNMP interfaces → Open traffic graphs**. To switch back, repeat with the previous connection type and a valid key. Use this same flow to rotate a key before revoking the old one.

## Discover SNMP interfaces

For standalone devices, use **Devices → Add Device → SNMP**. Enter the device IP and an optional display name, choose a saved SNMP v2c or v3 credential profile and select **Discover interfaces**. You can also skip discovery and select **Add Device** to use the generic SNMP profile. Saving a device queues it for polling. Check its status and Last Seen for confirmation. Selecting interfaces keeps generic system and health polling and replaces the default interface group with your selection.

For UniFi, open **Devices → Connected services → UniFi**, select the site and choose **SNMP interfaces**. Select a device and supply its private LAN IPv4 address and read-only v2c community. The poller must reach UDP 161. Use HTTPS or localhost for credential entry and a trusted management network for v2c, which sends the community in clear text. Choose **Discover interfaces**. Existing file-managed supplemental profiles support read-only inspection.

1. Filter the preview by name, alias or type. Ethernet and SFP candidates are preselected, including down links. Verify the suggestions. Type and name are hints, especially on virtual switches and mesh APs. A physical Ethernet graph on a mesh AP may legitimately show little traffic.
2. Include wireless, VLAN, bridge, tunnel or other interfaces as needed. An ambiguous name or missing RX/TX pair cannot be selected. The poller prefers 64-bit counters and accepts paired 32-bit counters, which can wrap between polls on busy links.
3. Optionally enter a display label. Graphs retain the original interface name for history. Save the device or choose **Enable SNMP**. TOD checks the selection again before saving. For UniFi it reuses the linked device or creates one when needed, and keeps the controller as the source of health and uplink data.
4. Allow up to five minutes for profile refresh and at least two successful polls. Open **Devices → device → Device details → Traffic**. The poller resolves names every cycle using IF-MIB ifName with ifDescr as fallback. Index changes alone do not break history. New names require explicit selection. Renames start a new series. Avoid summing an uplink with its underlying ports, bridges or VLANs.
5. For a wizard-managed UniFi device, **Disable SNMP** clears its community while preserving UniFi polling and history. To change the selection or labels, choose **Discover interfaces**, adjust the saved choices and select **Save interfaces**. The stored address and credential stay in place. Disable SNMP before disconnecting the site.

Port numbers are separate from interface indexes. TOD maps the verified Dream Router 7 layout only when both the five expected interface names and controller port numbers are present. Other devices use their reported interface names. Keep MikroTik devices on native RouterOS polling for configuration and backup features.

## Traffic visibility

**Minimum peak** filters the fleet and device Traffic views. By default an interface appears if either direction reaches 1 kbps during the selected range. Choose 10 kbps, 100 kbps, 1 Mbps or **Show all**. The browser remembers your choice. Selecting an individual interface bypasses the filter. Filtering leaves polling and stored history intact. On mesh access points compare wireless station or backhaul counters with the radio counters. Ethernet may be quiet. Label the link you confirm and avoid adding overlapping counters.

## Config editor

Choose an online device under **Configuration**. RouterOS uses its native menus. For linked UniFi devices, organization administrators can inspect reported ports and radios, site networks and Wi-Fi broadcasts. Site settings affect the whole site, even when opened from one access point. Devices without a configuration provider show monitoring only.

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

## Create, assign and remove site items

Choose **Create new** and review the site and values before submitting. TOD can create unmanaged VLANs, A and AAAA records, empty firewall zones, port lists, IPv4 block ACLs from one network and block policies between two zones. Policies can target TCP or UDP destination ports. Leaving ports blank matches every port. New networks, broadcasts, records, ACLs and policies start disabled. Verify the scope before enabling them.

For Wi-Fi, open a supported protected broadcast and choose **Create Wi-Fi from this broadcast**. The new SSID copies security including the passphrase, AP selection and schedule. Choose the native or a specific network. To use a new passphrase or create the first SSID, use UniFi Network.

- **Assignments** let you move a broadcast to another site network or change the zone of a supported network. Check reachability first.
- **Wi-Fi off schedule** uses site time. Choose an entire day or one same-day interval per weekday. Set all days to on to remove the schedule. The editor leaves complex schedules intact. An enabled schedule does not turn on a disabled SSID.
- **Firewall conditions** include zones, IP version, connection states, simple TCP/UDP matches, one network on unrestricted endpoints, and existing simple domain or numbered port filters. Other filters stay intact. Check the rule action and any remaining constraints in UniFi before changing scope.
- **Delete** requires a supported user-defined item. Disable active items and empty zones first. Type the exact name to confirm. TOD checks the revision again, checks network references and looks for zone and list references in policy, ACL and network inventories. These checks cannot detect every dependency. TOD never forces deletion. After submission, it verifies the item is absent. There is no undo.

If you see an unverified result, check UniFi Network before retrying. Controller versions and permissions can limit supported operations.

TOD re-reads the resource before issuing a full update and compares the result afterward. Avoid concurrent edits in UniFi Network. If verification fails, check the actual settings there before retrying. The audit log tracks requests and verification without recording setting values.

## Shared device navigation

In the standard view, **Overview**, **Health**, **Traffic** and **Alerts** are in the same place across vendors. Health only shows measured series. RouterOS configuration and remote access tools are specific to MikroTik. The Devices table shows a common Version column with separate board firmware where available. Use the UniFi filter for linked controller devices.
