# Add and organize devices

Use this page to add a router or an SNMP device to TOD, add many at once, put devices into sites and remove one. Adding a device tells TOD where it is and how to sign in. Polling starts by itself afterwards.

| You are | You can |
| --- | --- |
| Viewer | See devices |
| Operator | Add devices, create sites, assign devices to sites, tag them |
| Organization administrator | Also manage device credentials, and delete devices and sites |

A super admin first selects the organization in the header.

## Save a device login

A device credential is a shared login for one organization. RouterOS polling needs a username and password. You can enter them on one device or save a shared login. An SNMP device always uses a saved credential.

1. As an administrator, open **Settings → Device credentials → New device credential**.
2. Choose **RouterOS** for a username and password, **SNMP v2c** for a community or **SNMP v3** for a security name, level and passphrases.
3. Give the login a name and choose **Create device credential**. In **Add Device**, choose **Use a device credential** to reuse it on a router.

## Set up a RouterOS SSH key

You can give the browser SSH terminal and SSH jobs a separate login. Polling and WinBox keep the existing RouterOS login. Saving a key in TOD leaves the router configuration unchanged.

### Prepare the router

Use an OpenSSH key pair for a dedicated RouterOS user. Grant only the permissions needed for the work. A monitoring account may lack SSH, SFTP or backup permissions. Keep another administrator session open until you have tested the new login.

If you need a new pair, run [ssh-keygen](https://man.openbsd.org/ssh-keygen) in a private directory on your workstation. Choose an unused filename and enter a passphrase when prompted.

```sh
ssh-keygen -t ed25519 -f tod-backup -C tod-backup
```

For an existing user named `tod-backup`, upload **only the public file** `tod-backup.pub` in WinBox **Files**. Open **New Terminal** on that router and run the following command with your own filename and username.

```routeros
/user/ssh-keys/import public-key-file=tod-backup.pub user=tod-backup
```

On your workstation, run `ssh-keygen -lf tod-backup.pub` and keep the SHA256 fingerprint for comparison. See MikroTik’s [user SSH keys](https://manual.mikrotik.com/docs/authentication-authorization-accounting/user/) for supported formats.

### Save and assign the key

1. As an administrator, select the organization. Open **Settings → Device credentials → New device credential**. Choose **SSH key** under **Type**.
2. Give it a name and enter the **SSH username** on the router. Choose the matching OpenSSH private key file without `.pub`, or select **Paste private key** and include the first and last lines. The limit is 64 KiB.
3. Enter the passphrase if the key is protected. TOD uses it once to unlock the key and encrypts the key with OpenBao Transit. The saved private key cannot be viewed or downloaded.
4. Leave **Use a fallback password** off to test the key alone. Choose **Create device credential**. Compare the displayed fingerprint with the one from your workstation.
5. Open the device and choose **More actions → Edit device**. Check **SSH Port**, select the saved **SSH key** and choose **Save Changes**. Operators can also choose **New SSH key** directly in **Add Device** or **Edit device**.
6. In **Configure → Backups and restore**, choose **Back up now**. Confirm a new successful backup and a fresh polling result. If you only need shell access, open **SSH** and confirm the router identity.

**Fallback password** uses the same SSH username. RouterOS normally refuses SSH passwords on accounts that have a key. Check the [RouterOS SSH policy](https://manual.mikrotik.com/docs/management-tools/ssh/) before relying on fallback.

### Replace or detach a key

- **Rename.** In **Settings → Device credentials**, choose **Edit**. Change the name or description and save. The key and fingerprint stay the same.
- **Replace.** Check **Device assignments**. Install the new public key on each affected router first. Choose **Edit → Replace key**, enter the new login and choose **Replace SSH key**. Test each router with fallback off before removing the previous public key.
- **Detach.** In **Edit device**, select **Use RouterOS login** under **SSH key** and save. Check that the RouterOS login allows the required SSH operation. An administrator can delete the shared key once no devices use it.

The device’s [pinned host key](#when-a-routers-key-changes) identifies the router. **Settings → Terminal access** registers your personal public key for the [TOD operator terminal](remote-access.md#operator-terminal).

## Add one RouterOS device

1. Open **Devices** and choose **Add Device**. The dialog asks "What are you adding?". Choose **A device by address**. The **RouterOS** tab is shown.
2. Choose **Use a device credential** and select the login, or enter a **Username** and **Password**.
3. Enter the **IP Address**. **Display Name** is optional: TOD uses the router's own identity when it is blank.
4. Under **API Connection**, **Verify fingerprint before login** is the default. [Copy the fingerprint from WinBox](#verify-the-router-before-login) and paste it into TOD.
5. Leave **SSH key** on **Use RouterOS login** or [select a separate key](#set-up-a-routeros-ssh-key). Choose **Add Device**.

TOD checks the RouterOS connection before saving the device. Test SSH separately.

| API Connection | What it does |
| --- | --- |
| Verify fingerprint before login | Compares the certificate with your fingerprint before sending the RouterOS login. Available when adding one router by address. |
| TLS (automatic) | If the configured certificate authority cannot verify the router and no key is saved, TOD trusts the first key it receives and sends the login. A changed key stops polling. |
| TLS (skip certificate verification) | Encrypts, and checks nothing about who answers. |
| Plain API (unencrypted) | Uses the API port and sends the user name and password without encryption. |

On an existing device, administrators can change **TLS Mode** in **Details**. Selecting **Plain-Text** opens a warning with **Cancel** focused. Press Escape to keep the current mode and return to the selector. Changing to plain text requires a separate confirmation with **Enable Plain-Text**.

**Advanced ports** holds the API port (8728), the TLS API port (8729) and the SSH port (22). Change them only if the router uses others. The TLS API service (`api-ssl`) must be enabled on the router.

### Verify the router before login

Use a separate, trusted WinBox session to identify the router. This also works with self-signed certificates.

1. In WinBox, open **IP → Services**. Note the certificate assigned to **api-ssl**.
2. In **System → Certificates**, open that certificate and copy its SHA-256 fingerprint. Use all 64 hexadecimal digits. Colons between pairs are fine.
3. In TOD, leave **Verify fingerprint before login** selected, paste the fingerprint and choose **Add Device**.

If the certificate differs, TOD sends no login and saves no device. Check the address, TLS port and certificate in WinBox before trying again. If the poller is unavailable, restore it first.

After a successful login, TOD saves **TLS (automatic)** and remembers the public key. Renewing the certificate with the same key keeps the pin. SSH has its own host key.

**Add Multiple** and existing API clients keep their connection settings. To compare a certificate before login, add that router individually.

### What you should see

The device appears in the list. A successful API login shows it as online. If automatic setup could only check the port, its status stays unknown until the first poll.

### When it does not work

| What you see | What to check |
| --- | --- |
| "Connection failed. Check the IP address, port, and credentials." or a more specific message from the server | The address, that the API service is enabled on the router and reachable from TOD, and the sign-in. |
| "Username and password are required" | You chose manual credentials and left one blank. |
| No **Add Device** button | You are a viewer. Adding needs the operator role. |

### When a router's key changes

TOD remembers the public key of a self-signed API certificate and learns the SSH host key separately on first SSH use. If a pinned key changes, TOD stops that connection before login. A router reset or a new key can cause this warning.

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
2. Select an SNMP device credential. If the list is empty, create one first.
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
