# Install, upgrade and back up TOD

For a fresh host, start with the [quick start](../../QUICKSTART.md). For a running system, use [Updating](../DEPLOYMENT.md#updating). Do not run fresh setup over an existing installation.

## Install on a fresh host

Run `python3 setup.py` from the verified source directory. **Recommended** generates database and administrator passwords, uses compact (512 MiB) and leaves diagnostics off. Enter an administrator email and a DNS name. Keep HTTPS enabled to encrypt browser traffic, even if you don’t have a certificate yet. Caddy can request a certificate when you activate the site. Choose HTTP only for an isolated lab.

By default, the optional SSH text dashboard accepts direct connections only from the TOD server (`127.0.0.1`, port `2222`). This leaves browser access and your current Linux session unchanged. Choose your web server and decide whether to receive syslog, traps or flows. Select **Customize** to choose the build, enter passwords or configure email and the terminal.

**Setup diagnostics** are optional. In **Customize**, answer **Yes** to send setup results, timings and system details to `telemetry.theotherdude.net` until setup exits. For unattended installs, `--telemetry` opts in. Use `--no-telemetry` to skip reporting even if both flags are present.

At **Review installation**, choose **E** to change a setting, **Q** to cancel or **Enter** to proceed. For frequent polling consider standard (1 GiB). For heavier queries or more interfaces consider large (2 GiB). These are the PostgreSQL container memory limits. Reserve memory for the other services.

## If setup stops

Keep `.env.prod`, the data directories and the volumes together. **Back up and replace settings** generates new service passwords and is for empty storage.

- **Password prompt.** If setup can’t hide what you type, it stops before reading the password. Run setup in an interactive terminal on the server.
- **Dependency build or OpenBao setup.** Leave the installer open. Correct the reported problem in a second terminal. Choose **Retry** to repeat that step with your existing settings. If you already exited before OpenBao finished, preserve the key store and its handoff files. Resolve the bootstrap error before starting any application services.
- **Application build or pull.** Choose **Retry** after fixing the error. If you exit, use the two Compose commands printed for your build in the same directory. Wait for all five images to succeed before starting TOD. Run `python3 setup.py` and choose **Check services**. Review any saved web server draft and finish HTTPS. If you requested a collector, [add it after startup](collector.md#turn-the-collector-on).
- **Services started.** Use **Check services** and **Test HTTPS** in the maintenance menu. Check the failing service and its logs before changing settings.

Pressing Enter at a retry prompt exits. Unattended setup stops on failure without prompting. Reopening setup with an existing configuration opens maintenance.

## Choose your web server

Choose Caddy, nginx, Apache, HAProxy, Traefik or **Skip**. Without activation, the wizard saves the selected draft in `proxy-drafts/` and leaves the running web server alone. Use the existing server’s backup, validation and reload procedure. A draft for one site should never replace other sites.

On a fresh Linux installation, setup can activate an already running stock Caddy service. This option requires the standard systemd commands, a protected `/etc/caddy/Caddyfile` with the default welcome page or no sites, and a public DNS name pointing to this server. Make ports 80 and 443 reachable. Caddy can request a public certificate. Choose a draft for a private certificate or a custom service.

Choose **Activate Caddy after installation?** only if you want setup to replace the welcome page. The default is no. After the services start, setup validates the proposed site, uses sudo to back up the file beside the original and reloads Caddy. It routes `/api/*` to loopback port 8001 and everything else to port 3000. If the file changes before installation, setup stops activation. If reload fails it tries to restore the original, reloads it and reports the result. Keep the printed backup path. Choose **Test HTTPS** when ready.

## First sign-in

When services are ready, verify HTTPS. Find the generated `FIRST_ADMIN_PASSWORD` in the protected `.env.prod` file or use the password you set. Enter the administrator email and password. Choose **First time signing in, or no Secret Key?** and sign in. Choose **Create my Secret Key** in the browser. Save the Emergency Kit, check the box and choose **I Have Saved My Emergency Kit**. Keep this kit separate from the server backup.

## Check a running installation

Run `python3 setup.py` in the original production directory. Choose **Check services**, **Test HTTPS**, **Exit without changes** or **Set up the collector only**. The first two checks leave your configuration intact. Test HTTPS reads the configured address from the owner-only `.env.prod` file, even if Docker is down. For collection see [Collector](collector.md). Reserve replacement for an empty host. Existing data requires the upgrade procedure.

## Check HTTPS

A super administrator can open **Settings → This installation → HTTPS**. The address comes from `APP_BASE_URL`. Reading this setting makes no connection to the site. Set a DNS name such as `https://tod.example.org` with the standard HTTPS port and no path.

Choose **Test HTTPS** to check the server’s view of that address. TOD verifies the certificate and requests `/api/health` without logging in or following redirects. A matching TOD version and a valid certificate give a ready result and an expiry date in UTC. Open the site from an operator’s browser as well. DNS and certificate trust can differ between the server and that browser.

If the test fails, check the name and certificate chain, DNS from the API container, port 443, and the proxy route to the API. A login page, redirect or a different version of TOD will fail the check. There is no scheduled test, saved credential or background retry.

## Update V10 in place

V10.0.2 keeps your installation. Skip `setup.py`. Your organizations, devices, API logins and SSH key assignments stay in place.

1. Verify a complete [server backup](../DEPLOYMENT.md#backup-and-restore) and rehearse recovery on a copy. Save the previous images, environment, volume locations and Compose project name.
2. Follow [Updating](../DEPLOYMENT.md#updating) with the V10.0.2 source and matching images. Stop the old writers in a maintenance window. Run the migration service once.
3. Confirm exit status zero and schema 088. V10.0.1 already uses this schema. Start the matching API, poller and frontend together.
4. Check sign-in, device history and a fresh poll. Open WinBox in the browser. Take a new backup and check that its preview opens.

If a check fails, stop the new services. Restore the previous images, configuration and matching backup together.

## Update V10.0.0 in place

Use the [same steps](#update-v10-in-place). The migration moves schema 087 to 088. Check that each router has a polling login. A [separate SSH key](devices.md#set-up-a-routeros-ssh-key) is optional. Schema 087 cannot keep both assignments.

## Upgrading from schema 086

Back up the current installation, keep its volumes and follow [Updating](../DEPLOYMENT.md#updating). Stop the old writers. Run the migration job to schema 088 before starting V10.0.2 services. Sign-in settings stay optional until someone enrolls or an administrator sets a policy. Check [passkeys and recovery](#passkeys-and-recovery) before requiring enrollment.

## Upgrading from 9.15.4

Rehearse on a copy first. Take a backup with 9.15.4, save its checksum and retain the original images and configuration. A fully migrated 9.15.4 installation can go directly to the TOD 10 migration job. Preserve the Compose project name, storage and credentials. Verify the target schema before starting the new API and poller. Check device history and fresh readings after startup.

If recovery is necessary, restore 9.15.4 and its own data together. The 9.16 example below uses a different backup and applies only to that version.

## Which procedure

| You want to | Use | Take care |
| --- | --- | --- |
| Install TOD on a new host | [Quick start](../../QUICKSTART.md), then [automated setup](../DEPLOYMENT.md#automated-setup-recommended) | Use the upgrade procedure for existing hosts. |
| Check a new installation | [Verify a production installation](../DEPLOYMENT.md#verify-a-production-installation) | |
| Upgrade an existing installation | [Before replacing an existing API container](../DEPLOYMENT.md#before-replacing-an-existing-api-container), then [Updating](../DEPLOYMENT.md#updating) | Back up first. Run the migration job before starting the new API and poller. |
| Back up the server | [Backup and restore](../DEPLOYMENT.md#backup-and-restore) | The backup stops the key store briefly. Plan a short window. |
| Restore onto a clean host | [Restore on a clean host](../DEPLOYMENT.md#restore-on-a-clean-host) | Rehearse it in isolation before you need it. |
| Put HTTPS in front of TOD | The reverse proxy examples under `infrastructure/reverse-proxy-examples` | |
| Run on Kubernetes | [Kubernetes (Helm)](../DEPLOYMENT.md#kubernetes-helm) | |
| Change a setting | [Configuration](../CONFIGURATION.md) | |
| Turn on logs, traps and flows | [Run the collector](collector.md) | Off by default. For a running V10 production stack, use `python3 setup.py --collector` on its own. |

## What version 10 adds to a backup

Version 10 stores logs, traps and traffic flows in the same PostgreSQL database as everything else, so the regular database backup carries them.

| In the backup | Not in the backup |
| --- | --- |
| Passkey registrations, hashed recovery codes and organization sign-in policy | Private passkeys, the Secret Key, pending sign-ins and recovery codes in readable form |
| Stored logs, traps and flow minutes | Packets that were in transit |
| Sender assignments | Events not yet committed |
| Retention settings and usage counters | Messages still waiting in the broker |
| The list of unassigned senders and the collector's last report | |

After a restore, keep the collector off until you have checked the assignments, the retention settings and the storage limits, and regenerate the broker grants from the restored assignments. The details are in [telemetry storage and recovery](telemetry-recovery.md).

Downgrading the schema removes the tables version 10 added, with their data: stored logs and traps, sender assignments, retention settings and usage, flow minutes, flow exporters and interface links. Use a verified backup for recovery. This downgrade path has not been rehearsed.

To go back to 9.16, restore the backup you took before upgrading. See [return to 9.16 on the same host](#return-to-916-on-the-same-host) for the steps and for what was rehearsed.

## Addresses TOD now refuses

Version 10 reserves TOD's own service network. The Compose files pass `TOD_DEVICE_DENY_CIDRS` to the API and the poller, and it defaults to `172.30.250.0/24`, the network the shipped Compose files give the TOD containers. Earlier versions read the same setting but no shipped file set it, so nothing was reserved.

What changes on a Compose installation:

- The API answers "Address is reserved by the TOD operator" when an address inside that network is entered for a new device, a changed device address, a bulk import, a subnet scan, a service check, SNMP interface discovery, a remote agent's device, a local UniFi controller or a VPN monitoring target.
- Service checks that run from the TOD server never connect to an address in the list, or to any network the poller itself is attached to.
- A device already stored with such an address is not removed and its polling is not changed by this setting. Its address cannot be changed to another reserved address, and SNMP discovery and automatic VPN target setup against it are refused.

Before upgrading, look through your device list for addresses in `172.30.250.0/24`. From inside the containers that range is the service network itself, so such a row normally points at one of TOD's containers or at the Docker host's address on that network.

To reserve more, such as a management network TOD must never reach, set the variable in the environment file as comma-separated networks. Your value replaces the default, so keep the service network in it:

```
TOD_DEVICE_DENY_CIDRS=172.30.250.0/24,192.0.2.0/24
```

If you changed the subnet of the `tod` network in your own Compose file, set the variable to that subnet. If the value cannot be read as networks, the poller runs no service check from the server, and each result says "The server's reserved networks are not configured, so no check can run from it." The API then refuses every device address and check target with "Addresses cannot be checked: the operator's list of reserved networks is not valid." (HTTP 503) until the value is corrected. The API log names the faulty entry, once for each value.

On Kubernetes there is no default. Set `deviceDenyCIDRs` as described in the [chart README](../../infrastructure/helm/README.md#reserved-networks). Until you do, the API reserves no address, and every service check that runs from the server is refused with "The server's reserved networks are not configured, so no check can run from it."

## Site networks for WireGuard

`TOD_VPN_SITE_ROUTES` is the table of site networks each organization may reach through its tunnel. Version 10 reads it in two places: the API, as before, and the poller, which uses it to keep a service check out of another organization's site networks.

- The shipped Compose files now pass the value to both from the environment file you start the stack with, and use an empty table if it is not set there. Before, the API took it from its own environment file. A stack started without `--env-file` therefore sees an empty table where it used to see the file's. Check the effective settings before restarting.
- On Kubernetes, `api.vpnSiteRoutes` reaches both already.
- If the poller cannot read the table, it runs no service check from the server at all, checks of public addresses included. Each check then shows "The server's table of site networks cannot be read, so no check can run from it." A table that lists one organization twice counts as unreadable. The poller log says what is wrong with the table. Device polling is not affected. One mistake in this setting stops every check that runs from the server until it is fixed.

## Service checks run from the server

Version 10 runs service checks from the TOD server, in the poller. Three settings decide whether they run at all.

- **Reserved networks.** With `TOD_DEVICE_DENY_CIDRS` unset or unreadable, no check runs from the server. See [addresses TOD now refuses](#addresses-tod-now-refuses).
- **Site networks.** One mistake in `TOD_VPN_SITE_ROUTES` stops every check that runs from the server, checks of public addresses included, until it is fixed. See [site networks for WireGuard](#site-networks-for-wireguard).
- **Ping.** A ping check needs the poller's container to allow unprivileged ping sockets. TOD never opens a raw socket for it. Docker's default settings allow it. Where the container runtime leaves `net.ipv4.ping_group_range` at the kernel default, `1 0`, the socket is refused and each ping check reports "The server may not open a ping socket. Its administrator can allow unprivileged ping for the poller." That result says nothing about the target. To check, read `net.ipv4.ping_group_range` inside the poller's container: the range must include the group the poller runs as. Other kinds of check are not affected.

A ping check was run once from a poller in a container under Docker's default settings. A runtime that refuses the socket was not tried.

## Messages with new words

Version 10 uses the same five names in the sentences the server sends as on screen. Status codes, field names, error codes and paths did not change. A script that matched one of these sentences must match the new one. More sentences will follow in the same way.

| Before | Version 10 |
| --- | --- |
| Check the integration configuration on the TOD server. | Check the connected service's configuration on the TOD server. |
| Integration not found | Connected service not found |
| Duplicate integration ID. | Duplicate connected service ID. |
| No wizard-managed SNMP profile found. | No wizard-managed SNMP collection template found. |
| No supplemental SNMP profile. | No supplemental SNMP collection template. |
| A dedicated profile is required. | A dedicated SNMP collection template is required. |
| Device or profile already exists. Check the inventory. | Device or SNMP collection template already exists. Check the inventory. |
| SNMP profile not found | SNMP collection template not found |
| System profiles cannot be modified | Built-in SNMP collection templates cannot be modified |
| System profiles cannot be deleted | Built-in SNMP collection templates cannot be deleted |
| Cannot delete profile: | Cannot delete SNMP collection template: |
| Choose an SNMP profile or supply a community to test | Choose an SNMP device credential or supply a community to test |
| Choose a RouterOS profile. | Choose a RouterOS device credential. |
| Profile name must be 1-255 characters | Name must be 1-255 characters |
| No stored SSH credentials; configure a device credential or SSH key profile | No stored SSH login; configure a device credential with a password or an SSH key |
| An agent can run 100 checks. | A remote poller can run 100 checks. |
| Credential profile not found | Device credential not found |
| Cannot delete: profile is assigned to devices | Cannot delete: device credential is assigned to devices |
| Choose an SNMP v2c or v3 credential profile. | Choose an SNMP v2c or v3 device credential. |
| Selected interfaces require an SNMP credential profile only. | Selected interfaces require an SNMP device credential only. |
| Generic SNMP profile is missing. | Generic SNMP collection template is missing. |
| or SSH key profile; allow its SSH login before retrying. | or its SSH key device credential; allow its SSH login before retrying. |
| Pre-upgrade SSH backup failed. Check SSH port and credentials or SSH key profile. | Pre-upgrade SSH backup failed. Check SSH port and credentials or its SSH key device credential. |

## Sign-in after the upgrade

Version 10 makes the one-time account security setup compulsory where every address in `CORS_ORIGINS` is HTTPS. Before upgrading, look at `CORS_ORIGINS`: one leftover `http://` entry turns this off for the whole installation, and cookies are then not marked Secure.

Expect this on the first day. On an HTTPS installation every account that never finished the security setup is limited to the setup after the upgrade. That includes the installation's first administrator, if they never finished it. Until such a person finishes the setup they cannot open devices, alerts or **System health**, and cannot change their password. Tell people before you upgrade that their first sign-in will ask for the setup, and that they must keep the Emergency Kit it gives them. An account that had finished the setup signs in as before. API keys keep working.

Where every address is HTTPS:

- An account that never completed the setup gets a session for setup only at its next password sign-in. It can complete the setup or sign out. **Cancel** signs out. Everything else is answered with "Finish account security setup to continue." (HTTP 403), so such an account cannot create an API key until the setup is done.
- The setup dialog shows the Secret Key first and enrols the account only after the person confirms it is saved. Leaving part-way leaves the password working. The dialog says: "An Emergency Kit from an earlier attempt that you did not finish is void. Only the Secret Key shown next will work." That holds for an attempt left before **I Have Saved My Emergency Kit** was pressed. If you pressed it and then left, that attempt may have enrolled the account: keep that kit. Sign-in then needs the password and that Secret Key.
- A script that signs in with the password of such an account stops working. Give it an [API key](api-keys.md).
- A password session opened shortly before the upgrade stays unrestricted until its access token expires. That is 15 minutes unless you changed `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`.

Where any address is plain HTTP, sign-in works as before. The setup cannot run without HTTPS, so accounts that have not completed it are protected by a password only. TOD says so in three places:

- The sign-in page, where setup cannot run: "Account security setup is unavailable without HTTPS. On this address accounts are protected by password only."
- **System health**, naming the addresses: "Account security setup is unavailable without HTTPS, and this install has a configured address that is not HTTPS (…). Accounts that have not completed setup are protected by password only."
- The API's start-up output in production: "WARNING: CORS_ORIGINS has an origin that is not HTTPS (…). Account security setup is not enforced and cookies are not marked Secure. Use only https:// origins to turn both on." The API still starts.

On Kubernetes the chart no longer has a default for `api.env.corsOrigins`. It refuses to render without it: "api.env.corsOrigins must be set to the HTTPS address people use to reach TOD, for example https://tod.example.com". A Helm upgrade that relied on the old default, `http://localhost:3000`, stops at render until you set the value.

The server's side of this was seen once on a database upgraded from 9.16 data, under an HTTPS address and under a plain HTTP one. In that data nine of ten accounts had never finished the setup. Completing the setup was not part of that run. None of it was seen in a browser or on a cluster.

## Passkeys and recovery

Passkeys add a second sign-in check after TOD accepts your password and Secret Key. Your Emergency Kit still holds the Secret Key needed to unlock data on a new device. **Remember this device** can save that key locally. It does not turn off passkey verification.

Choose one trusted HTTPS address with a DNS name that people can use on all their devices. Configure it in `CORS_ORIGINS`. When you allow several HTTPS addresses, set `APP_BASE_URL` to the exact sign-in origin, including any port. Use the same address when you restore the database. An IP address alone does not enable passkeys. Remove old HTTP entries before enrollment. Check your devices can reach that name and trust the certificate. A browser or security key that can verify the user with a PIN or biometrics is required.

To enroll, open **Settings → Your account → Manage passkeys → Add passkey**. Confirm your password and, on a device you haven’t remembered, enter the Secret Key from your Emergency Kit. Give the passkey a name you will recognize. Follow your device’s instructions, then save the codes. The optional text download contains the actual codes. Keep it private.

At sign-in, choose **Use passkey** when prompted. You can cancel without removing a passkey. To change devices, add a second passkey before removing the first one. Adding or removing a passkey signs out your other sessions. Opening a router does not repeat the sign-in prompt.

Enrollment is optional by default. A tenant administrator with a working passkey and recovery codes can require enrollment for administrators and operators, or for everyone in the organization. This applies when signing in and at the next session refresh. A portal administrator enrolls independently of the organization selected in the header. Existing access tokens last until their configured expiration. A user who has turned on MFA must verify it even if the organization later makes it optional.

Save the eight single-use recovery codes separately from the Emergency Kit. If you lose access to your passkeys, sign in with your password and Secret Key, choose recovery, and register a replacement passkey. Completing replacement revokes the old registrations, recovery codes and earlier sessions. Keep the new codes. A password reset does not remove MFA. Losing every passkey and all recovery codes can lock you out. Test a second passkey before retiring the first.

The authentication tables travel with the PostgreSQL backup. A restore rolls back the passkeys and unused codes to that point in time. Review them immediately, replace old codes, and revoke sessions made after the backup. Never run an older API against a database with active passkeys. Migration 087 refuses to drop populated authentication tables. Rehearse recovery from a pre-upgrade backup before enabling the policy.

## Add TOD to a phone’s home screen

You can install the same web interface on your phone. There is no app store account, separate client or extra server to set up. Use a trusted HTTPS address. Keep the usual local network or VPN connection to TOD.

- On [iPhone](https://support.apple.com/guide/iphone/iphea86e5236/ios), open the address in Safari. Choose **Share → Add to Home Screen**, turn on **Open as Web App** if offered, then tap **Add**.
- On [Android](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid), open it in Chrome. Choose **Install and create shortcut → Install** in the menu. Some versions show **Add to Home screen**.

Open the new icon before you start phone sign-in. If the icon opens a separate sign-in screen, tap **Use desktop** there. Your camera can open the regular browser instead of the installed web app.

After a successful online visit, the app can show a connection message on launch if the server is unavailable. Restore connectivity and tap **Try again**. The app does not store a copy of the network for offline viewing.

## Sign in a phone

Use the same trusted HTTPS address on both devices. The phone needs network access to TOD. Keep using your usual local network or VPN. Phone sign-in works after you finish account security setup.

1. On your signed-in computer open **Settings → Your account → Sign in a phone**.
2. Scan the QR with your phone and check the address. If you already added TOD to your home screen, open it from there and tap **Use desktop** instead.
3. On the phone tap **Show code**. Enter those eight characters on your own computer within two minutes. Never approve a code sent to you.
4. Check the account on the computer and choose **Approve sign-in**. Verify your passkey. If you have no passkey and your organization allows that, confirm your password and, if needed, the Secret Key from your Emergency Kit on the computer.
5. Check the email on the phone, then tap **Sign in on this phone**. If you don’t recognize it, tap **Cancel**.

The QR opens the sign-in page. It contains no account details or keys. Your phone gets its own session with your account’s permissions. Your local vault stays locked on the phone. To use data encrypted with your vault key, choose password sign-in with your Secret Key instead. Signing out revokes sessions on your other devices too.

If the request expires or you close the page, start again with a new code. If the phone loses its connection while confirming, reopen TOD to check whether you’re already signed in.

## What changed in the restore script

`restore.sh` in version 10 says what it will not do before it changes anything.

- Check the first line for the version of the restore script and the version of the release files in the target directory. Stop if either is unexpected. The script continues even if the versions differ.
- Without `--force` it checks the whole target first. If anything is in the way it changes nothing and prints one list: "This target is not ready. Nothing was changed. Do the following in this order, then run the restore again." Each entry comes with the command to run. The entries are: running containers of this installation, an existing `.env.prod` or `.env`, a Git store that is unreadable or not empty, a key store destination that already holds data, and a database destination that already holds a database.
- Without `--force` it no longer stops running containers itself. It lists them with the `docker compose … down` command to run. With `--force` it still stops them. If it cannot, it stops with "The stack could not be stopped. Nothing was changed." and names what is still running.
- A key store volume that already exists, or a database directory that is not empty, can only be looked into with the database image. If that image is not on the host, the restore is refused: the destination "exists and cannot be looked into, because the image … is not on this host." A volume created empty in advance on a host without the image is therefore refused. Load or build the image first, or choose a volume name that does not exist yet. A destination that does not exist yet is not affected.
- If you select a new key store volume by putting `TOD_OPENBAO_DATA_VOLUME=` and a new name in front of the command, the script writes that line into the restored environment file and prints "Recorded TOD_OPENBAO_DATA_VOLUME=… in .env.prod" and "That line is the only difference from the environment file in the archive". The start command it prints at the end then uses the restored volume.

`backup.sh` changed too: if it fails or is interrupted while the key store is stopped, it starts the key store again before it exits. See [what the backup script checks](../DEPLOYMENT.md#what-the-backup-script-checks).

## Return to 9.16 on the same host

Use this to go back to 9.16 on the host you upgraded, from the backup you took with 9.16 before the upgrade. Everything recorded since that backup is lost. To restore onto another host instead, see [restore on a clean host](../DEPLOYMENT.md#restore-on-a-clean-host).

You need the backup archive taken with 9.16, its SHA-256 from your own record, the 9.16 release files and images, and `scripts/restore.sh` from version 10.

1. Stop the stack with the Compose command you normally use, ending in `down`. Do this first, while `.env.prod` is in place: Compose needs that file to find the stack. Never add `-v`. You see each container removed.
2. Put the 9.16 release files back in the installation directory, including `setup.py`, the Compose files and `VERSION`. Then copy version 10's `scripts/restore.sh` over the 9.16 one. Only that one file.
3. Move the environment file aside: `mv .env.prod .env.prod.before-restore`. Keep it. It holds the upgraded installation's settings and the key that opens its key store.
4. Move the database directory aside: `mv docker-data/postgres docker-data/postgres.before-restore`. If the move is refused, repeat it with `sudo`.
5. Move the configuration backup store aside: `mv docker-data/git-store docker-data/git-store.before-restore`. Always do this on the same host. The restore refuses a store it cannot read or that is not empty.
6. Choose a name for a new key store volume, one that is not in use, and run the restore with it:

   ```
   TOD_OPENBAO_DATA_VOLUME=tod_openbao_restored ./scripts/restore.sh --sha256 "$TRUSTED_BACKUP_SHA256" backups/tod-backup-YYYYmmdd-HHMMSS.tar.gz
   ```

   Check the first line. The restore script should be from V10 and the release files should say **TOD 9.16.0**. If the files show another version, press Ctrl-C and check step 2. The script continues unless you stop it.
7. Run the `docker compose … up -d` line the script prints at the end, exactly as printed. The volume name is in `.env.prod` now, so this start and every later one use the restored key store.
8. Check as after any restore: sign in, look at device and alert history, and see a device being polled.

What you should see in step 6, in this order: "Stack is down", "Wrote .env.prod", "Recorded TOD_OPENBAO_DATA_VOLUME=tod_openbao_restored in .env.prod", "That line is the only difference from the environment file in the archive", each store restored, "Restore complete", and one line each for "Device credentials:" and "Config backups:" ending in "verified" or "not proven". "verified" there is the script's word: it decrypted one stored sample. "not proven" means the backup held nothing to try.

Left on the host, untouched: `.env.prod.before-restore`, `docker-data/postgres.before-restore`, `docker-data/git-store.before-restore` and the old key store volume. Together they are the upgraded installation. Remove them only when you are sure you will not go forward again.

### When it does not work

If you run the restore without steps 1 and 3 to 5, it changes nothing and prints one list of what is in the way, each entry with its command, in this order: containers still running, the environment file, the configuration backup store, the key store volume, the database directory. Do them in that order and run it again. If the environment file was moved before the stack was stopped, the list says to put it back first, stop the stack, then move it aside again.

### What was rehearsed and what was not

- The steps were rehearsed once, on a 9.16 built from source at the commit version 10 started from, not on a released 9.16 package.
- After the return, sign-in worked and one SNMP device was polled. No RouterOS device was polled. The script did decrypt one stored device credential.
- Configuration backups were not proven, because the rehearsal data held none. The script said so itself: "not proven".
- A wrong credential being refused was not shown.

### With 9.16's own restore script

You can leave out the copy in step 2 and use the script that came with 9.16. Steps 1 and 3 to 6 are the same, and all of them must be done before the first run. That script differs in four ways:

- It reports one refusal for each run, not a list.
- When it refuses, it leaves a restored `.env.prod` behind. Move it aside again before the next run.
- It prints "Stack is down" whether or not the stack stopped, and it prints no version line.
- It does not record the volume name. After the restore and before the printed `up -d`, add the line `TOD_OPENBAO_DATA_VOLUME=` with your new name to `.env.prod` by hand. Without it, `up -d` starts the key store on the old volume.

### Backups taken after a return

A backup taken after a same-host return carries the key store volume's name in its environment file. To restore such a backup beside the original installation on the same host, as a second directory and Compose project, set `TOD_OPENBAO_DATA_VOLUME` to a new, unused name for the run. Without it the restore points at the original installation's key store and refuses.

Never use `--force` for a restore beside a running installation. `--force` overwrites the key store it is pointed at.

## After an upgrade

- Test every notification channel. See [get alerted](alerts.md#send-alerts-somewhere-add-a-channel).
- Check that devices show fresh readings, not only that they are listed.
- If the collector was on, check that each source row under **Connected services** returns to **Receiving**. See [check source health](logs-and-traps.md#check-source-health).
