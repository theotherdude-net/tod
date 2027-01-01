# Firmware upgrades

## Automatic extra-package downloads (9.11.0)

Start a device upgrade or staged fleet rollout from the Firmware page. No extra-package option or manual archive extraction is required. TOD inventories the device's installed packages and downloads the target RouterOS NPK plus matching extras from MikroTik's official `all_packages-{architecture}-{version}.zip` archive.

- Disabled installed packages are included. Packages listed as available but not installed are excluded.
- Downloads use the job's target version and device architecture. For example, an arm64 device with `routeros`, `container` and `wifi-qcom` receives all three NPKs for the target release.
- RouterOS 6 bundled subpackages are covered by the main bundle; separately installed packages retain their separate layout.
- TOD creates a mandatory configuration backup, validates the downloads and rechecks the package inventory before transferring files. A backup failure, missing required package, ambiguous inventory or changed inventory stops the job.
- Transfers reserve `/.tod-firmware-upgrade` and use temporary filenames that RouterOS will not install. TOD checks file sizes and promotes the complete set to NPK filenames before rebooting.
- After reconnecting, TOD requires the exact target RouterOS version and every originally installed package at that version before reporting success.

Upgrades can reboot the device. Use a maintenance window and review the job's failure message before retrying.

## Requirements and limits

The API needs outbound HTTPS access to MikroTik's download server and a writable firmware cache. The device credentials need access to package inventory, configuration backup, SFTP upload and reboot.

TOD refuses an upgrade when root-level NPK files or another staging reservation already exist. Inspect these files and any earlier job before retrying. A failed transfer attempts to remove its own staged files; incomplete cleanup is reported in the job error.

Resolve scheduled RouterOS package changes before starting a TOD upgrade. Cross-major package-layout migrations and upgrades crossing the RouterOS 7.13 wireless-package split require the RouterOS updater. TOD does not automatically choose replacement wireless drivers or add optional packages that were not installed.

MikroTik documents package installation and downgrade behavior in its [RouterOS package manual](https://help.mikrotik.com/docs/spaces/ROS/pages/40992872/Packages).

## SSH authentication

Upgrades run over SSH and verify the router against the host key pinned for it on first use (shown on the device page under **Pinned identity**). If the key has changed, the upgrade is refused before any login; compare the fingerprint the device page shows with the router and choose **Accept new host key** there. See [Compose and Helm trust settings](DEPLOYMENT.md#trust-settings-for-the-9124-security-patch).

RouterOS 7.25 accepts about ten SSH logins a minute, counted for the whole router, and answers any more with "permission denied" even when the password is right (measured on 7.25.3). TOD therefore tries a refused login again after 10 seconds and after another 20. A scheduled backup whose login is refused tries again an hour later. If a router reports refused logins while its password is correct, look in its log for other programs or a password scan reaching SSH.

Backups and firmware jobs use the device’s **SSH Port** (default `22`). Keep the RouterOS API login for polling. Check that the SSH account can export configuration, create and download a binary backup, read the package inventory, upload over SFTP and reboot.

### Set up an SSH key in V10.0.1

1. Install the public key on the router for the SSH user. See [Set up a RouterOS SSH key](10/devices.md#set-up-a-routeros-ssh-key).
2. As an administrator, open **Settings → Device credentials → New device credential** and set **Type** to **SSH key**. Operators can choose **New SSH key** in **Edit device**. Enter the SSH username and import the OpenSSH private key. Enter the key passphrase if needed. Verify the saved fingerprint against your public key.
3. On the device, open **More actions → Edit device**. Select the key under **SSH key** and choose **Save Changes**.
4. Choose **Configure → Backups and restore → Back up now**. Verify a new successful backup before scheduling an upgrade. A failed mandatory pre-upgrade backup stops the job.

The key fingerprint identifies the login. **Pinned identity** identifies the router. Changing the login leaves the host key check in place.

### Manage keys through the API

Use an authenticated operator or administrator session in the device’s organization. These assignment fields require V10.0.1. V10.0.0 does not have a separate SSH selector.

- **Create.** Send `POST /api/tenants/{tenant_id}/credential-profiles` with `name`, `credential_type` set to `ssh_key`, `username` and `private_key` in OpenSSH format. Supply `key_passphrase` for a protected key. Omit `password` for key-only login. The response includes `id` and `ssh_public_key_fingerprint`.
- **Assign.** Send `PUT /api/tenants/{tenant_id}/devices/{device_id}` with `{"ssh_credential_profile_id": "<profile-id>"}`. Keep `credential_profile_id` for the polling login. On creation, include the normal RouterOS login or polling profile alongside the SSH key.
- **Detach.** Send `{"ssh_credential_profile_id": null}` to the same device endpoint to use the RouterOS login again. Omitting this field leaves the assignment unchanged.
- **Replace.** Send `PUT /api/tenants/{tenant_id}/credential-profiles/{profile_id}` with the new SSH username, private key and any passphrase or fallback password. Send just `name`, `description` or both to edit the label without replacing the login.

TOD encrypts the private key with OpenBao Transit and discards the import passphrase. An assigned key can fall back only to a password saved with that SSH user, and only if the [router’s SSH policy](https://manual.mikrotik.com/docs/management-tools/ssh/) allows it. The API host’s default keys and SSH agent are never used.

## Production cache mount

The production Compose API service mounts:

```yaml
volumes:
  - ./docker-data/firmware-cache:/data/firmware-cache
```

The host directory must be writable by the API container's UID 1001. The installer creates and assigns ownership to this directory. `FIRMWARE_CACHE_DIR` defaults to `/data/firmware-cache`; downloaded NPKs and extra-package archives are cached there.

For an existing installation, update the Compose files from v9.11.0 and recreate the API container using the same Compose files and environment file used for that installation. Pulling the new image alone does not add the mount. See [Deployment](DEPLOYMENT.md#storage-configuration) and [Configuration](CONFIGURATION.md#firmware).

## Verification in 9.11.0

Tests cover archive selection, corrupt or incomplete downloads, package inventories, transfer failures and post-reboot version checks. A real arm64 hAP ax³ was downgraded from 7.20.6 to 7.20.5 with `routeros`, `container` and `wifi-qcom`. The released TOD backend service then ran a PostgreSQL-backed upgrade job to 7.20.6: mandatory configuration backup, complete-package transfer, reboot, reconnect and exact package verification. The job reached `completed` in 74.33 seconds. Configuration commands matched the pre-test export; the backhaul reconnected and the body radio reported running with zero clients. Temporary test credentials were removed.

This exercised the backend job rather than the browser workflow. The harness used legacy encrypted credentials and the backup service's plaintext fallback with OpenBao unavailable; backups were kept in a restricted local directory. RouterOS 6 archive extraction was tested against the official 6.49.19/mipsbe archive; there was no live RouterOS 6 hardware test.
