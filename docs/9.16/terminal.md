# Operator terminal on 9.16

Open the Rust terminal over SSH for fleet triage and incident history. The bundled gateway calls the TOD API over a private Unix socket. A standalone gateway uses HTTPS. Each login selects one organization. The terminal never connects directly to the RKS database, controller or device.

## Regular Docker installation

The 9.16 source installer builds the Rust terminal in Docker. Choose the **Operator terminal** address and port during setup. The default is local-only on `127.0.0.1:2222`. For remote workstations choose the Docker host’s private LAN IPv4 address and restrict that port to trusted networks. SSH uses its own TCP listener, separate from the web proxy and management SSH. For unattended setup use `--ssh-bind` and `--ssh-port`. Existing installations can set `TOD_SSH_BIND` and `TOD_SSH_PORT` in the Compose environment and recreate the API and terminal services after migration 067. Use the matching 9.16 images for all services.

1. Sign in to TOD. If you administer multiple organizations, select the organization you want to work in.
2. Open **Settings → Terminal access**. Give the key a name. Paste one OpenSSH public key from a `.pub` file and select **Add SSH key**. Keep your private key on your workstation. Ed25519, ECDSA and RSA (2048 bits or more) are supported. Each key belongs to one user in one organization. Register up to ten per organization per user.
3. Copy the displayed command, for example `ssh -p 2222 tod@192.0.2.20`. For a non-default identity add `-i ~/.ssh/my_key` before the destination. Compare the host fingerprint with Settings on first use. For a loopback installation run on the server or use `ssh -J account@server -p 2222 tod@127.0.0.1` with an authorized jump account.
4. Press **?** to browse views. Viewers have read-only monitoring. Operators and administrators also have configuration history, templates and confirmed alert actions. Use **Revoke** in Settings to remove a key. New logins fail and existing sessions lose access on the next API request. Already rendered data can remain on screen.

The bundled path requires only OpenSSH on the workstation. TOD manages individual terminal credentials internally and rechecks active membership and role on requests. The regular API key management page is separate. Keep the `terminal_host` and `terminal_runtime` Docker volumes private and back them up with the database. The first stores the server identity. The second stores the API socket, public key entries and per-registration credentials. If registration files are lost, revoke and register the affected keys again. A missing server identity changes the fingerprint. Verify it independently before reconnecting.

## Optional standalone gateway

Operators only need OpenSSH. On a Linux gateway with current stable Rust and Cargo, Docker Engine, Bash and OpenSSH tools, run this from the repository root. Use a separate port, public key and organization API key for each operator. The installer accepts one bare Ed25519, RSA or NIST ECDSA public key. Keep the private identity on the workstation.

```sh
terminal/gateway/install.sh https://monitor.example.org \
  00000000-0000-4000-8000-000000000001 "$HOME/alice.pub"
```

Replace the origin, organization UUID and public key path. Use an HTTPS origin reachable from the container. Enter the scoped API key at the hidden prompt or pipe it from a secret manager. The installer builds the locked release binary with Cargo, creates a dedicated Docker network and volume, prints the SSH host public key and starts a key-only gateway on **127.0.0.1:2222**. It restarts automatically unless stopped. It leaves the existing SSH daemon alone.

- Set `TOD_PORT` to choose a different loopback port. Set `TOD_CA` to an absolute path to a trusted, container-readable PEM certificate for a private HTTPS origin.
- Set `TOD_ALERT_ACTIONS=1` only for operators allowed to acknowledge and silence alerts. The API key also needs **alerts:write**. See scope details below.
- For a fully cached build, `CARGO_NET_OFFLINE=true` prevents Cargo downloads. Docker may still need Debian packages and the base image. No Rust installation is required on the operator workstation.

For users with an existing SSH jump account authorized to forward to this loopback port, add a workstation SSH entry like this. Replace the jump destination with your existing trusted host alias and choose a unique host key alias per gateway.

```sshconfig
Host tod-lab
    HostName 127.0.0.1
    Port 2222
    User tod
    ProxyJump my-gateway
    HostKeyAlias tod-lab
    StrictHostKeyChecking yes
    IdentityFile ~/.ssh/tod_alice
    IdentitiesOnly yes
    ForwardAgent no
    RequestTTY yes
```

Verify the printed public host key with the administrator over a trusted channel. Put `tod-lab` followed by a space and that public key on one line in `~/.ssh/known_hosts`. Run **`ssh tod-lab`**. The jump account is separate from the TUI. Use the manual gateway setup below for operators without jump access.

For the default port, check `docker logs tod-gateway-2222`. To rotate credentials or upgrade, stop and remove only the gateway container with `docker stop tod-gateway-2222 && docker rm tod-gateway-2222`, then rerun the installer on the same port. The named volume preserves host identity and holds the owner-only API key. Revoke the previous key in TOD. For retirement, revoke access, remove the container and securely retire the volume and network of the same name. Protect Docker administration and volume backups as secrets.

## Manual gateway and optional Cargo launcher

Follow the [key-only OpenSSH gateway setup](../9.15/README.md#log-in-with-an-ssh-key) with the 9.16 binary. Install it on the gateway from this checkout and use the same version on workstations that use the launcher.

```sh
cargo install --locked --path terminal
tod connect -i ~/.ssh/tod_alice tod-alice@monitor.example.org
```

Verify the SSH host key independently first. The gateway must trust the certificate for the TOD HTTPS origin. Give each operator a separate restricted account, key file and forced command. Use a private, owner-only regular file for the organization API key. The operator's workstation needs only its SSH identity and host trust. Keep the existing management SSH service separate.

Start with **devices:read** and **alerts:read**. **config:read** is optional and also permits sensitive downloads outside the terminal. Grant it only to operators authorized for that scope. To enable acknowledgement and one-hour silence, the gateway administrator must enable `--allow-alert-actions` and grant **alerts:write**. No additional write access is required.

## Find a device

Press **/** on the main list, enter a hostname, address, model, site, status or device type, then press **Enter**. An empty search clears the filter. Search runs across the returned fleet before paging. The directory displays 25 results per page. Use **↑↓** to select, **←→** or **Page Up/Down** to change pages, and **Home/End** for the first or last row on a page. From a firing alert the device shortcuts use its associated device.

Press **!** to show only devices that need review. Press it again to return to the full set of search matches. Press **1** to clear both filters. Searching for **MikroTik**, **UniFi**, **Proxmox VE** or **SNMP** uses the same platform names as the web directory. The underlying device type remains searchable too.

An online device with missing, unreadable or older-than-ten-minute contact time appears as **stale** and counts under **Other**. The directory, overview and dependency list use the same cutoff. This display rule leaves the recorded status unchanged. It uses the gateway clock and does not follow changes to a browser's contact threshold.

At widths below 65 columns the device name stays beside the status. The selected address and model move below the list. Press **Enter** to inspect longer values and **←→** to scroll the details.

Press **?** to open the view menu. Select with arrows and **Enter**, or use a lowercase shortcut. Use **/** inside a list to filter its loaded rows, **←→** to scroll long lines, **r** to refresh, **t** to switch between dark and light themes, and **Esc** or **q** to go back. On the main list, Esc or q ends the session.

| Key | View |
| --- | --- |
| 0 / 1 / 2 | Fleet counts and devices needing attention, directory, firing alerts |
| ! | Toggle Needs review |
| 3 / h | [RKS history](local-models.md#terminal-history) for the organization or selected device |
| 4 / 5 / 6 | Most recent 200 events, up to 10 wireless issues, sites |
| 7 / 8 | Alert rules and the latest 200 resolved alerts |
| 9 / v | Device groups and tags |
| n | Recorded parent relationships, including gateway and host dependencies. No live discovery. |
| Enter or i | Device identity, firmware, site, last contact, polling errors, tags and groups |
| g / c | Interface traffic and CPU/memory charts |
| w / m / l | Latest wireless readings, SNMP metric names, latest 100 device alerts |
| o | Stored syslog and trap events for the selected device, or the organization when none is selected. **/** searches text, **↓** on the last row reads older events, **r** reloads. Requires logs:read on a gateway key. See [collector](../10/collector.md#reading-stored-logs-and-traps). |
| b / f / p | Backup timeline, latest 200 configuration changes, template list. Requires config:read. |
| a / s | On a firing alert, acknowledge or silence for one hour. Confirm with uppercase **Y** or cancel with Esc. |

## Read a traffic chart

Select a device, press **g**, filter the interface list with **/**, press **Enter** to finish filtering and **Enter** again to open the selected interface. The interface list reflects collected data. A wireless uplink can have empty controller rates even when a physical or mesh interface has traffic. Choose the sampled interface for that connection. The terminal never sums overlapping sources.

- **1**, **6**, and **d** show one hour, six hours or a day using one-, five- or fifteen-minute averages. The first and last UTC buckets may be partial. Peaks are the maximum reported samples across the selected range and can exceed the chart's highest average.
- RX and TX share a vertical scale by default. Press **z** to scale each independently when a larger stream obscures the smaller one. Compare numeric labels when using independent scales. A dot represents measured zero. A gap or dash represents unavailable data.
- **←→** moves the cursor and pauses live updates while inspecting earlier buckets. **Home** jumps to the beginning. **End** resumes live updates. Narrow terminals show a moving window. Use a UTF-8 monospace terminal at least 36 columns by 14 rows.
- **c** uses the same controls for CPU and memory on a fixed 0–100% scale. Memory peaks reflect the highest bucket average.

The directory still reads the organization summary and pages locally. GET responses over 8 MiB are rejected. Filters on snapshots operate only within the indicated limits. Use the web app for configuration changes, restores, firmware operations, remote sessions, integrations, administrative System Health and graphical maps. The SSH gateway does not inherit browser permissions.
