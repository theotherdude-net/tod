# Add and organize devices

Use this page to add a router or an SNMP device to TOD, add many at once, put devices into sites and remove one. Adding a device tells TOD where it is and how to sign in. Polling starts by itself afterwards.

| You are | You can |
| --- | --- |
| Viewer | See devices |
| Operator | Add devices, create sites, assign devices to sites, tag them |
| Organization administrator | Also manage device credentials, and delete devices and sites |

A super admin first selects the organization in the header.

## Before you add: a credential profile

A device credential is a saved sign-in that many devices share. The **Add Device** form still calls it a credential profile: it is the same thing. When the password changes you change it in one place. An SNMP device always needs one. A RouterOS device can use one, or a user name and password typed for that device alone.

1. As an organization administrator, open **Settings → Device credentials** and choose **New device credential**.
2. Choose the **Type**: **RouterOS**, **SNMP v2c** or **SNMP v3**.
3. Give it a **Name** and fill in what the type asks for: user name and password, a community string, or the SNMP v3 security name, level and passphrases.
4. Choose **Create device credential**.

Use an account on the router that can do only what you want TOD to do. A read-only account is enough for monitoring.

## Add one RouterOS device

1. Open **Devices** and choose **Add Device**. The dialog asks "What are you adding?". Choose **A device by address**. The **RouterOS** tab is shown.
2. Choose **Use credential profile** and select the profile, or enter a **Username** and **Password**.
3. Enter the **IP Address**. **Display Name** is optional: TOD uses the router's own identity when it is blank.
4. Leave **API Connection** on **TLS (automatic)** unless you have a reason to change it. See the table below.
5. Choose **Add Device**.

TOD tries the connection before it saves a RouterOS device.

| API Connection | What it does |
| --- | --- |
| TLS (automatic) | Checks the router's certificate against the configured CA, or remembers the router's key on first contact. If that key later changes, polling stops until someone accepts the new one. |
| TLS (skip certificate verification) | Encrypts, and checks nothing about who answers. |
| Plain API (unencrypted) | Uses the API port and sends the user name and password without encryption. |

On an existing device, administrators can change **TLS Mode** in **Details**. Selecting **Plain-Text** opens a warning with **Cancel** focused. Press Escape to keep the current mode and return to the selector. Changing to plain text requires a separate confirmation with **Enable Plain-Text**.

**Advanced ports** holds the API port (8728), the TLS API port (8729) and the SSH port (22). Change them only if the router uses others. The TLS API service (`api-ssl`) must be enabled on the router.

### What you should see

"Device added successfully", and the device in the list. Its status is unknown until the first poll, then online or offline.

### When it does not work

| What you see | What to check |
| --- | --- |
| "Connection failed. Check the IP address, port, and credentials." or a more specific message from the server | The address, that the API service is enabled on the router and reachable from TOD, and the sign-in. |
| "Username and password are required" | You chose manual credentials and left one blank. |
| No **Add Device** button | You are a viewer. Adding needs the operator role. |

### When a router's key changes

The first time TOD connects to a RouterOS device it remembers the device's API certificate and its SSH host key. If the device later presents a different one, TOD refuses to send it the user name and password. That protects the sign-in from another machine answering on the router's address. It also happens after you reset a router or replace its certificate.

What you see on the device's page:

- "Certificate changed: polling is stopped". The device shows as offline.
- "SSH host key changed: SSH to this device is refused". Backups and other SSH jobs fail until you decide.

To continue:

1. Get the router's real fingerprint from a network you trust. For the certificate, compare with `fingerprint` in `/certificate print detail` on the router. For the host key, the page shows the SHA-256 fingerprint in the form `ssh-keygen -l` prints.
2. Compare it with the fingerprint shown under the presented certificate or host key.
3. Only if they match, choose **Accept new certificate** or **Accept new host key** and confirm.

Press Escape to close the warning without accepting a change. Focus returns to the button you used to open it.

After a certificate is accepted, polling resumes on the next cycle. After a host key is accepted, backups and other SSH jobs use it from then on. If the device presents yet another key afterwards, it is refused again.

Accepting needs the operator role and a signed-in person. No API key can do it. Every acceptance is in the audit log with the old and new fingerprints.

## Add one SNMP device

For switches, radios and anything else that speaks SNMP and is not RouterOS.

1. Choose **Add Device** and the **SNMP** tab.
2. Select an SNMP credential profile. If the list is empty, create one first.
3. Enter the IP address. The name is optional and defaults to the address.
4. Optionally discover the device's interfaces and pick the ones to chart. If you skip discovery, the default SNMP profile is used. What TOD can say about the state of each interface is on the [link health](link-health.md) page.
5. Choose **Add Device**.

TOD does not try an SNMP device before saving it. You see "added. Polling will confirm availability." A wrong community or address therefore shows up as an offline device after the first poll, not as an error here.

## What "Add Device" offers

**Add Device** opens on one question, "What are you adding?", with three choices.

| Choice | What it does | Who can use it |
| --- | --- | --- |
| A device by address | TOD connects to one RouterOS or SNMP device and starts polling it. Needs its IP address and a credential. | Operators and administrators |
| A controller | TOD reads the devices a UniFi or Proxmox VE controller manages. Needs a read-only API key or token from the controller. Offers **Connect UniFi** and **Connect Proxmox VE**. | Super admins |
| A network to scan | TOD finds RouterOS devices only, by their API ports 8728 and 8729. Needs an address range of up to 4096 addresses and a RouterOS login. | Operators and administrators |

A choice you may not use stays visible and says "Not available to you." with the reason. **Change what you are adding** at the top returns to the question.

### Scan a network for RouterOS devices

1. Choose **Add Device**, then **A network to scan**.
2. Under **Scan Subnet**, enter the **Network CIDR**, such as `192.0.2.0/24`. A /24 scans 254 addresses.
3. Start the scan. TOD lists the addresses that answered, with **IP Address** and **Hostname**.
4. Tick the devices to add, or choose **Select All**. Enter the **Username** and **Password** they share and add them.

The scan finds only devices that answer on the RouterOS API ports. An SNMP-only device is not found: add it by address. "Scan failed. Check the CIDR format." means the range was not accepted.

These steps were read from the screens' code and were not run.

## Add many devices

1. Choose **Add Device**, then **Add Multiple** on the RouterOS or SNMP tab.
2. Select the device credential all of them share.
3. Enter the addresses, one per line.
4. Optionally enter a **Hostname Prefix**. `tower-ap-` names the devices `tower-ap-01`, `tower-ap-02` and so on.
5. Submit the form.

TOD then lists every address with its result and shows how many succeeded and how many failed. A failed address does not stop the others. Fix the failed ones and add only those again: do not repeat the whole batch.

One request takes at most 500 devices. Use separate batches for different device types and different device credentials.

The same dialog has a **VPN** tab when WireGuard is enabled for the organization. It is for a router that reaches TOD through the tunnel. See [forward services over WireGuard](wireguard-services.md).

## Open a router’s settings from the map

Choose **Network** → **Map**. Select the marker for an online RouterOS device and choose **Configuration**. This opens **Configure** on that device. Use **Find a setting** to look up what you want to change.

For the general editor, choose **Changes** → **Configuration**, or open **Search** and choose **Configuration** in the command palette. If the header shows **All organizations**, select one organization there first. Then choose a device in the editor.

Check when a removal takes effect before you confirm it.

- In **Configure** → **Turn on basic protection**, choosing **Remove** in **Remove Address?** adds the removal to your pending changes. It takes effect when you apply them.
- In the general editor, choosing **Delete** in **Delete this entry?** sends the change to the router immediately, without automatic rollback.

In either dialog, press Escape or choose **Cancel** to leave without making the change. Focus returns to the button you used to open the dialog.

## Read the topology map

Select one organization and open **Topology → Discovery & Dude maps**. Click a device to see its status and address. Choose **Open** in the details box to go to its device page.

Use **Hide link labels** to see the lines on a crowded map. **Show link labels** brings the captions back where they fit. Tab to a map button and press **Space** or **Enter** to use it. To move the map, drag an empty area. With focus on the canvas, hold **Space** and scroll to pan. Release **Space** to zoom again with the wheel.

To leave the map by keyboard, press **g** then **d** for **Overview** or **g** then **v** for **Devices**. Press the second key within one second. Using **Space** on a button cancels the shortcut and activates the button.

## Put devices into sites

A site is a physical place: a tower, a roof, an equipment room. Sites let you filter the device list and see one location's health.

1. Create the site. Open **Network**, then **Sites**, and choose **New site**. A super admin chooses the organization in the header first. A site needs a **Name**. **Address**, **Latitude**, **Longitude**, **Elevation (m)** and **Notes** are optional.
2. Open **Devices** and tick the devices that belong there.
3. Choose **Assign to site** in the bar that appears and pick the site.

The same bar starts a maintenance window for the selected devices and adds a tag to them. Tagging works on at most 1,000 selected devices at a time.

## Delete a device

Only an organization administrator can delete a device.

1. Open **Devices**, open the actions on the device's row and choose **Delete device**.
2. Confirm. This cannot be undone.

What goes with the device in version 10:

- Its assignment as a sender of logs, traps or flows is removed.
- Its stored traffic flows are deleted.
- Its stored logs and traps stay in the organization until they expire, and no longer name the device.

A device that has forwarding rules managed through WireGuard must have those rules cleaned up, and a failed cleanup blocks the deletion. See [change or remove access](wireguard-services.md#change-or-remove-access).

## Limits

| Limit | Value |
| --- | --- |
| Devices in one "Add Multiple" request | 500 |
| Devices in one tagging action | 1,000 |
| Ports | 1 to 65535 |
| SNMP at add time | Not tested. The first poll shows whether it answers. |

## API

The **Device credentials** screen is for organization administrators. The API also lets an operator create and change a device credential, and only an administrator delete one.

An API key with `devices:write` can add devices, and one with `devices:read` can list them and the device credential names. Deleting a device needs a signed-in organization administrator. See [API keys](api-keys.md) and the [route list](api-key-routes.md).
