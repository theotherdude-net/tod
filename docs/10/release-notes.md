# The Other Dude V10

For a new installation, [verify the source archive](../../QUICKSTART.md#install), extract it and run `python3 setup.py`. Choose **Customize → Build from source** to build locally. After setup, check the version under **Account → About**. For an existing installation, start with [Before you upgrade](#before-you-upgrade).

## V10.0.2

- **Router identity.** Add Device now asks you to [verify the certificate before login](devices.md#verify-the-router-before-login) when adding one MikroTik by address. Self-signed certificates still work. Existing connections, bulk imports and API clients keep their settings.
- **WinBox in the browser.** WinBox checks for an active session each time you open it. You can reconnect immediately after closing a session. Controls stay on screen on phones, and resizing returns keyboard focus to WinBox.
- **Setup and monitoring.** Setup stops if it cannot hide a password. Certificate monitors now verify the server during the TLS handshake and still report certificate problems when the server is rejected.
- **Backups and changes.** Configuration and firmware jobs check the organization when loading device logins. Shared logs omit template names, submitted backup references and provider error text on the affected paths.

[Update V10 in place](install-and-upgrade.md#update-v10-in-place) after verifying a complete backup. V10.0.1 and V10.0.2 share schema 088.

## V10.0.1 device SSH keys

Import an OpenSSH key under **Settings → Device credentials** or choose **New SSH key** while adding or editing a RouterOS device. Verify its fingerprint and choose which routers use it. Polling and WinBox keep their existing login. [Set up and rotate a key](devices.md#set-up-a-routeros-ssh-key).

An existing V10.0.0 installation [updates in place](install-and-upgrade.md#update-v1000-in-place). Take a complete backup and allow a maintenance window for schema 088.

## Sign-in and recovery

- **Optional MFA.** Add a passkey under **Settings → Your account → Manage passkeys**. Administrators can require one for administrators and operators, or for everyone in their organization. [Check HTTPS and recovery requirements](install-and-upgrade.md#passkeys-and-recovery) before enforcing a policy.
- **Phone access.** [Add TOD to your home screen](install-and-upgrade.md#add-tod-to-a-phones-home-screen) or use your phone browser. From **Settings → Your account → Sign in a phone**, scan the QR code and enter the phone’s code on your computer. Approve it, then confirm the account on the phone. [Phone sign-in](install-and-upgrade.md#sign-in-a-phone) leaves the vault locked.
- **Emergency Kit.** The kit explains when to use your Secret Key and when to use a separate recovery code. The dialog fits narrow screens and opens Print once per tap.

## Devices and operations

- **Devices.** From **Network → Map**, choose **Configuration** on an online RouterOS device to open its **Configure** view. **Changes → Configuration** still opens the general editor.
- **Remote access.** WinBox runs in the browser. The separate workstation launcher has been retired. The internal browser tunnel requires a per-session capability, and the Compose files no longer publish the tunnel port range.
- **Incidents and logs.** Incident pages reuse shared upstream paths. Log search can stop once it has enough matches for the page and its continuation. The collector copies less text, and the SNMP reader allocates memory only for valid counters.
- **Topology.** Large maps take less work to lay out and zoom. Device names and status are easier to read where lines cross. Space activates a focused button and cancels a pending navigation shortcut.
- **Keyboard and screen readers.** Confirmation dialogs return focus to the control that opened them. More warnings, firewall fields and rule menus have accessible labels or descriptions.

Version 10 shows what happened on a network, not only what is up or down. Router logs, SNMP traps, traffic flows and service checks sit next to the readings TOD already had, and related alerts become one incident. The interface is new.

## Before you upgrade

Use an isolated copy for upgrade testing. Keep the original host and its volumes intact.

1. Take a [complete system backup](../DEPLOYMENT.md#backup-and-restore) with your current release. Record the SHA-256 and test recovery.
2. Follow [Updating](../DEPLOYMENT.md#updating) for your starting version. A fully migrated 9.15.4 installation can keep its storage. You do not need to install 9.16 first. A 9.16 test build at schema 067 uses the same migration job. Build the dependency images before the outage. Verify the target schema before starting the API and poller. V10.0.0 uses **087** and V10.0.1 uses **088**.
3. Look for devices with an address in `172.30.250.0/24`. TOD now [reserves that network](install-and-upgrade.md#addresses-tod-now-refuses).
4. Tell people who never finished security setup. On an HTTPS installation they are asked to [finish it at sign-in](install-and-upgrade.md#sign-in-after-the-upgrade) before they can do anything else.
5. To roll back, restore your original version and its matching backup together. Changes since the backup will be lost. The [9.16 rollback procedure](install-and-upgrade.md#return-to-916-on-the-same-host) applies only to a 9.16 source installation.

## What is new

- **A new interface.** Four places replace the side menu: Overview, Network, Changes and Records. Search finds devices, pages and settings from anywhere.
- **Incidents.** When a site loses its uplink, the devices behind it become [one incident](incidents.md) with a timeline: alerts, logs, traps and who changed what on the router.
- **Alerts of every organization.** A super admin can work through [one list](alerts.md#alerts-of-every-organization) instead of one organization at a time.
- **Logs and traps.** Routers and other equipment can [send syslog and SNMP traps](logs-and-traps.md) to TOD. You choose which organization each sender belongs to.
- **Traffic flows.** See [who used the bandwidth](traffic-flows.md) on a link, from NetFlow, IPFIX or sFlow.
- **Service checks.** Check TCP, HTTP and DNS from the server or a [configured remote poller](remote-agent.md#run-a-check-from-the-poller). Remote ping needs socket permission. Certificate expiry runs on the TOD server only. The server and the supplied poller do not run traceroute.
- **Link health.** Links that lose packets, count errors or drop to a lower speed are [named](link-health.md).
- **Configure.** One page of settings for a router, with each change shown in words and as commands before it is sent.

The collector that receives logs, traps and flows is [off until you turn it on](collector.md) and uses no resources until then.

## What changed

- A device that comes back after an outage is seen within about two minutes. It could take 15.
- A template push that cuts TOD off from a router is now undone by the router itself within two and a half minutes. TOD reports it as reverted only once the router answers again.
- TOD copes with the limit of about ten SSH logins a minute in RouterOS 7.25. A refused login no longer ends a router's scheduled backups.
- Restore refuses a target that is not ready, and lists what to do, before it changes anything.
- The terminal image is built on Alpine and is a sixth of its former size.

## Known limits

- On crowded topology maps, lines can still cross link captions. Use **Hide link labels** to follow the lines.
- An incident does not name a likely cause yet, and does not show what the network map looked like at the time. The terminal and the desktop companion do not show incidents.
- Changes made on the Configure pages, firewall rules included, are shown before they are sent but are not checked against the router again and are not undone by themselves. Use a template when a change could cut you off.
- An incident cannot be edited: alerts cannot be moved in or out of it, and it sends no notification of its own. The alerts in it do.
- Restore is refused when the backup's firewall or interface lists differ from the running ones, because TOD could not be sure of getting back in.
- On an installation without Internet access, signing in takes about five seconds while NATS is stopped.

## Licensing

Prices and existing keys are unchanged. Community covers up to 250 devices on your own or affiliated networks. See [pricing and access rules](licensing.md).

[Version 10 manual](manual.md)
