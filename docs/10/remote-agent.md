# Remote polling agent

Use a remote poller when the TOD server cannot reach a site directly. Install one agent at the site and pair it with the organization that owns the devices.

The [Rust agent](../../remote-agent/) runs under a dedicated unprivileged account. The target packages are Linux x64 and ARM64, and Windows x64. Check which builds are available for your version before you start. Each site needs outbound HTTPS to TOD and local access to its approved targets. The executable includes native SNMPv3 and v2c, SQLite and TLS. Only optional Nagios checks need separately installed programs. Complete the server migration before pairing. The host administrator controls the plugins and all arguments. TOD assigns names and device addresses. The host independently approves what runs. Normal polling opens no inbound listener. Remote UDP receipt is experimental and has no supported sender setup in this version. Use the [central collector](collector.md) for logs, traps and flows. The agent accepts no shell command field, plugin uploads or Nagios configuration imports.

## Install on Linux with systemd

Use the installer for the machine at the site. Run `uname -m` if unsure. `x86_64` uses **x64**, `aarch64` uses **ARM64**. Verify the file against the checksum supplied with the same build. Use a new account and service on a clean systemd host. For an existing manual installation, use the upgrade instructions below.

1. Download the installer first. Then enroll the site in Connected services and transfer `agent.json` to the same directory. The installer needs the standard Linux account tools, `runuser`, GNU file utilities, gzip and tar. The binary and unit are included.
2. For Linux x64 run `sudo sh ./TOD-Agent-V10-linux-x64.run ./agent.json`. Substitute `arm64` for `x64` on ARM64. Confirm the displayed address and enrollment ID before creating the local account. Paste the separate pairing code at the hidden prompt.
3. Wait for **Connected**. Check `systemctl status tod-agent.service` and the last contact under **Remote pollers**. Use the same installer without a file to resume. For an expired code, revoke the old enrollment, generate a new one and rerun with its new file. A paired host refuses a replacement file.

The service runs as `tod-agent`. Its read-only configuration is `/etc/tod-agent/agent.json`. Private state lives in `/var/lib/tod-agent`. Add approved targets locally and restart the unit after changes. The packaged unit writes only to private state and temporary storage. Keep profiles outside home directories.

Run the new installer with `--update` to keep the account, configuration, token, queue and running state. Use `--remove` to stop and remove the service and program. This keeps the private state and service account for recovery. Revoke the enrollment in TOD before retiring the host. The options `--help`, `--license` and `--verify` work without sudo. The embedded checksum checks for damage. Compare the installer to an independently trusted checksum before running it.

## Install the Windows service

Use the matching Windows x64 setup program on a Windows host with a desktop. Verify its SHA-256 against the copy from your distributor. Confirm administrative elevation for installation. The service runs under the Windows virtual account `NT SERVICE\TODAgent`. Pairing prompts use the separate code from TOD. No password is required for this virtual account.

1. Open **TOD Agent Setup** on the remote machine before generating a code. In TOD, select Windows when enrolling the site. Transfer the downloaded `agent.json` to the host.
2. Choose **Browse**. Check the HTTPS address and ID. Paste the one-time code and choose **Install and pair**. Confirm the server. Wait for **Connected** and check the last contact in TOD.
3. In Windows **Services**, check **TOD Agent**. Setup enables automatic startup after the first successful contact. The program and `agent.json` are in `Program Files\TOD Agent`. Only the dedicated `State` folder is writable by the service.

Run the installer again for **Update or repair**. A pending first contact can be retried with the retained token. For a rejected code with no token, use a fresh enrollment and file. Stop the service before editing approved targets, then start it again. Use **Remove** or Windows **Installed apps** to unregister the service. Configuration and private state remain. Revoke the enrollment separately in TOD.

## Run a check from the poller

Pairing alone leaves service checks off. Choose a TCP service that the server and poller can both reach. On the poller host, stop **TOD Agent** or `tod-agent.service`. As an administrator, edit `agent.json` in `Program Files\TOD Agent` on Windows or `/etc/tod-agent` on Linux.

Add this top-level field, separated from the other fields by a comma. Replace the example with the service address. Keep `/32` to approve one IPv4 address.

```json
"check_targets": {
  "networks": ["192.0.2.33/32"]
}
```

Start the service and wait for a new heartbeat in **Connected services**. In **Network → Checks → Add check**, choose **TCP**. Enter the same address and the service port. Under **Run from**, select both locations. Enable the check and compare the two results under **Details**.

Continuous polling is required. `--once` skips service checks. The poller can run TCP, HTTP and DNS checks. Ping depends on local socket permissions. Certificate expiry runs on the TOD server only. The server and the supplied poller do not run traceroute. SNMP assignments are separate.

## Bundle local downloads

For an offline portal, place the verified installer files and `SHA256SUMS` in `frontend/agent-installers/` before building the frontend. List each local SHA-256 in lower case followed by two spaces and the exact installer name. Only the two V10 Linux installer names and `TOD-Agent-V10-windows-x64.exe` are recognized. The build checks each file and emits it under its digest. Files are served as public static assets. Never place settings, keys or pairing codes in packages. An absent platform has no download link. A local `npm run build` may instead use the `TOD_AGENT_INSTALLERS` directory. The browser makes no request for a package until the operator chooses a download.

## Build and upgrade

If you build from source, use Rust 1.94 or later, Cargo and a C compiler for bundled SQLite. On Windows use the x64 MSVC toolchain and its Windows SDK. On Linux, build for the agent host and install the binary as an administrator. Keep it outside the writable state directory.

```sh
cd remote-agent
cargo test --locked
cargo build --release --locked
sudo install -m 0755 target/release/tod-agent /usr/local/bin/tod-agent
```

For the Linux installer, use Python 3.11 or later on the build machine. With a matching Linux musl toolchain, build for `x86_64-unknown-linux-musl` or `aarch64-unknown-linux-musl`. For example, from the `remote-agent` directory run the following after installing the target and matching C compiler.

```sh
cargo build --release --locked --target x86_64-unknown-linux-musl
python3 installer/build_linux.py target/x86_64-unknown-linux-musl/release/tod-agent
sh target/installers/TOD-Agent-V10-linux-x64.run --verify
```

For a native Windows agent, open an x64 Developer PowerShell with the MSVC tools, Windows SDK and Rust installed. Run the following from the source root. Keep the resulting program separate from installed services.

```powershell
Set-Location remote-agent
cargo test --locked
cargo build --release --locked --target x86_64-pc-windows-msvc
.\target\x86_64-pc-windows-msvc\release\tod-agent.exe --version
```

To build the graphical installer on Windows, use x64 Developer PowerShell with the MSVC and Windows SDK tools, Rustfmt and Clippy. From `remote-agent`, run `.\installer\windows\build.ps1`. It tests the service and installer, embeds the program and notices and prints a checksum for `target\installers\TOD-Agent-V10-windows-x64.exe`. An offline build uses `-Offline` with the locked sources already cached. The script does not sign the installer.

For an existing Python installation, stop the old service first. Back up the state directory, configuration and token privately. Keep the original agent ID, origin, token path and SQLite directory. The binary reads both existing queue formats. Check the profile directives below, make the state directory 0700 and the token and SNMP files 0600. Update the service command to `tod-agent /etc/tod/agent.json`. Run it once with `--once` before restarting continuous collection. Existing enrollments need no new pairing code. Run only one process per ID.

## Prepare a dedicated account

Prepare the host before requesting a code. On a fresh Ubuntu host with a new `tod-agent` account, the following commands give that account a private state directory. Check for an existing account, installation or files first. For an upgrade preserve the current paths.

```sh
sudo useradd --system --user-group --no-create-home --home-dir /var/lib/tod-agent --shell /usr/sbin/nologin tod-agent
sudo install -d -o tod-agent -g tod-agent -m 0700 /var/lib/tod-agent
sudo install -d -o root -g tod-agent -m 0750 /etc/tod-agent
```

On Windows, use a dedicated standard account. Avoid shared service identities. Leave the executable and configuration in a location the account can read but cannot modify. For automatic setup, use the exact state folder `%LOCALAPPDATA%\TOD-Agent` with `%LOCALAPPDATA%\TOD-Agent\<enrollment-id>.token` as the token path. JSON strings escape each backslash as `\\`. Pairing creates the private folder under that Windows account. Use the same account for the test and scheduled runs. If providing your own paths, use absolute local paths, restrict the folder and files to that account, SYSTEM and Administrators, and let files inherit permissions. Existing permissions stay unchanged.

Run `.\tod-agent.exe .\agent.json --pair` from PowerShell in the folder with both files. Paste the code at the prompt. Test with `.\tod-agent.exe .\agent.json --once`. For a continuous service, use the Windows installer before pairing. It registers **TOD Agent** with the Service Control Manager. The `--service` switch is reserved for that manager. The first service start pairs and checks in before setup reports success. Subsequent starts can buffer offline. The service and a manually paired user have different private storage. Choose one method per installation.

For optional Windows plugin checks, use administrator-owned `check_*.exe` files in a dedicated administrator-owned folder. The account needs read and execute access only. The folder and program must have simple allow-only permissions with write access restricted to SYSTEM and Administrators. The worker starts a new Windows job for each approved name, so a timeout also stops its descendants. Only use trusted programs. Batch and shell scripts are unsupported. A host that lacks unprivileged ICMP reports ping as unsupported. Never elevate the agent to enable it.

## Enroll from Connected services

1. In TOD, select an organization and open **Connected services → Enroll remote poller** as an organization administrator. Use HTTPS or a localhost tunnel for this step. The agent always requires an HTTPS origin with a trusted certificate. A private CA can be supplied with an absolute `ca_file` path.
2. Select **Remote host** for the machine at the site. Download its installer before generating a code. A server without that package points to **Build from source** in the product manual. Enter a site label and interval (30–3,600 seconds). Select up to 100 existing devices, including reviewed Dude imports, and up to 100 locally defined Nagios check names. You can start empty. Choose **Generate pairing code**. Check **TOD HTTPS address** from the site's perspective. Select **Download agent.json** and transfer the file to the host. It contains the enrollment ID and a unique token path. Keep the dialog open. The code is separate and expires after ten minutes. If it is lost, revoke the pending enrollment and start again.
3. Review the downloaded file with **View file**. To verify it offline before installation, run `tod-agent agent.json --check-setup`. Check the printed HTTPS address and enrollment ID. This command accepts only the empty template for that operating system and makes no connection. The template has no local targets or listeners. Keep the downloaded ID, origin and token path. For a first connection with no targets, skip the SNMP example and go to step 5. This example adds one local SNMP target.

```json
{
  "managed": true,
  "id": "00000000-0000-4000-8000-000000000003",
  "origin": "https://tod.example.org",
  "state_dir": "/var/lib/tod-agent",
  "token_file": "/var/lib/tod-agent/00000000-0000-4000-8000-000000000003.token",
  "snmp": {
    "192.0.2.25": {
      "version": "3",
      "config_dir": "/etc/tod-agent/edge",
      "interfaces": {"eth0": 2}
    }
  },
  "checks": {}
}
```

4. Put a private `snmp.conf` (0600) in each target’s absolute `config_dir`. The native reader accepts the following six directives for v3. Replace the example values locally with the read-only account settings. Use different authentication and privacy passphrases of at least eight bytes. Keep them out of arguments, logs and TOD.

```text
defSecurityName REPLACE_WITH_USER
defSecurityLevel authPriv
defAuthType SHA-256
defAuthPassphrase REPLACE_WITH_AUTH_SECRET
defPrivType AES
defPrivPassphrase REPLACE_WITH_PRIVACY_SECRET
```

   Match the device's authentication setting. Supported values include SHA (SHA-1), SHA-224, SHA-256, SHA-384 and SHA-512. AES means AES-128. For a device that requires v2c, explicitly set version `2c` and put only `defCommunity` followed by the community in its profile. There is no automatic fallback. Use literal values without quotes, one per line. Empty lines and whole-line comments are allowed. Includes and additional Net-SNMP directives are unsupported. Restrict read access on the device to the source address it actually sees after any NAT.

   Polling uses UDP 161 and sysUpTime.0. Optional IF-MIB counters require matching ifName and ifIndex, up to 32 per device. Mismatched names and unsupported 64-bit counters produce gaps. Allow two successful samples for a rate. To run plugins, use the same local `plugin_dir`, `timeout` and `checks` fields as the file-managed example below.

5. As the service account, run the following commands from the directory containing the reviewed file. Pair once. At the hidden prompt, use **Copy code**, paste the code and press Enter. Run the second command for one poll. Use the last command under your service manager after the test succeeds.

```sh
tod-agent agent.json --pair
tod-agent agent.json --once
tod-agent agent.json
```

6. Check **Connected services → Remote pollers** for contact, queue depth, drops and results. The row shows results that need attention, up to five. **Show all results** lists every one. **Assignments** replaces the list. **Add remote device** creates a monitoring-only inventory entry for an address not already in the organization. Add that address on the host too and restart the process after local changes. Changing a device IP suspends the old mapping until reviewed. Inventory, graphs and alert history remain available after revocation.

### Run a manual Linux installation continuously

On a new host, place the reviewed file in `/etc/tod-agent/agent.json` with owner `root`, group `tod-agent` and mode `0640`. The service and the pairing command must use the same account and state directory. If you have already paired the host, skip the pairing command.

```sh
sudo install -o root -g tod-agent -m 0640 agent.json /etc/tod-agent/agent.json
sudo -u tod-agent /usr/local/bin/tod-agent /etc/tod-agent/agent.json --pair
sudo -u tod-agent /usr/local/bin/tod-agent /etc/tod-agent/agent.json --once
```

Once the test succeeds, save the following unit as `/etc/systemd/system/tod-agent.service`. Leave existing services in place during an upgrade and review their paths instead.

```ini
[Unit]
Description=TOD remote poller
After=network-online.target
Wants=network-online.target

[Service]
User=tod-agent
Group=tod-agent
UMask=0077
ExecStart=/usr/local/bin/tod-agent /etc/tod-agent/agent.json
Restart=on-failure
RestartSec=15
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now tod-agent.service
systemctl is-active tod-agent.service
```

Check **Connected services → Remote pollers** again after two polling intervals. A recent contact with no assigned devices verifies the connection only. Look for a current result from each approved device. If a manual test reports **Agent already running**, stop the service before testing and start it again afterward.

### Verify a deployment

For RouterOS, check the installed version before choosing an authentication algorithm. [RouterOS 7.25](https://download.mikrotik.com/routeros/7.25/CHANGELOG) added SHA-2 for SNMPv3. Match RouterOS `SHA256` with `defAuthType SHA-256` and AES-128 with `defPrivType AES`. Existing SHA-1 users keep their settings after a firmware upgrade until explicitly changed. To migrate, verify a backup first, update a single dedicated read-only user and its local profile together, then confirm fresh readings before changing more devices.

Each UDP request has a two-second timeout and one retry. Allow extra time for SNMPv3 discovery and each group of six interfaces. Check that a full cycle fits the configured interval, especially across a VPN.

Use `tod-agent agent.json --once` for a single cycle. A zero exit status confirms delivery, which may include an UNKNOWN reading. Check each device for OK and compare two successive counter samples. Exit 1 means pending delivery or a local error. Exit 2 indicates rejected agent authorization. For unattended enrollment, supply the one-time code via a protected pipe with `--pair --code-stdin`. Use the normal hidden prompt for interactive setup.

For a source checkout, the optional hardware test takes a file containing just the address-to-profile object from the `snmp` field. It polls only those approved devices, requires a matching counter pair for every configured port and does not send data to TOD.

```sh
TOD_TEST_TARGETS=/etc/tod/targets.json cargo test --locked --release live_profiles -- --ignored
```

### Delivery and outages

Under **Connected services → Remote pollers**, connected, offline and pending agents stay visible. Expand **Show revoked and expired remote pollers** to see previous enrollments and their last contact. Results expire after seven days. Enrollment records remain available.

The agent sends HTTPS POST requests to `/api/agents/{id}/pair`, `/heartbeat` and `/results` under the same agent path. Preserve the Authorization header in the reverse proxy. TOD stores only credential digests. A revoked credential stops uploads immediately. A disconnected worker can continue locally cached checks until it contacts TOD. Stop the service on the host to halt collection immediately.

Keep clocks synchronized. TOD places each reading at the time the agent's clock gave it, not the time it arrived. A reading stamped more than seven days back, or more than 30 seconds ahead of the server's clock, is ignored. Protect the state directory because plugin output and pending samples are stored there. The agent retries oldest first. TOD ignores duplicate, unassigned and older-than-seven-day results. Replayed history older than three intervals does not change current alerts. Budget enough time for sequential polls. Three missed intervals mark an agent offline. When devices are assigned, one agent outage event is attached to a representative device. Plugin failures and missing SNMP responses also appear in Active Alerts. A plugin-only agent without a device reports results on Connected services. These events do not provide separate notification routing.

### Offline buffer

Upgrade the server before the agents. Older servers reject a heartbeat reporting more than 2,000 waiting results. Keep the same state directory. Existing queued results get a fresh retention window on upgrade and keep their original measurement times.

By default, the agent keeps up to 24 hours of polling results on local disk. For 100 devices polled every minute, allow for 144,000 readings a day plus any plugin and service checks. At each polling cycle, the agent expires old entries. When storage or record limits are reached, the oldest entries go first. Watch the queue and cumulative drop count under **Connected services → Remote pollers**.

To change the defaults, add this optional field to the top level of the agent JSON file and restart the agent.

```json
{
  "offline_buffer": {
    "hours": 24,
    "max_mib": 256,
    "max_records": 4000000
  }
}
```

Use whole numbers from 1 to 168 hours, 1 to 4,096 MiB and 1 to 4,000,000 records. The first limit reached applies. The space budget covers active SQLite pages for the polling queue and its index. Leave extra room for metadata, journal files and the separate datagram queue. SQLite can reuse freed pages without shrinking the file. A lower limit can discard waiting results immediately on restart.

## File-managed Nagios deployments

Existing file-managed agents continue using the following procedure. They appear under **Connected services → Remote checks**. That button is there once one is set up. Their credentials are managed in the server file.

### Pair a site

1. Generate a different random token per agent. Store the raw token only on the agent host. For example, from a private provisioning directory outside the repository run the following once. It prints only the SHA-256 digest.

```sh
umask 077
set -o noclobber
openssl rand -hex 32 | tr -d '\n' > agent.token
openssl dgst -sha256 -r agent.token | cut -d ' ' -f 1
```

2. Put this JSON array in a private file readable by the TOD API. Set `TOD_AGENTS_FILE` to its path and restart the API. Replace the IDs with the organization UUID, a stable site UUID and a new agent UUID. Replace the digest placeholder. Keep check names unique.

```json
[{
  "tenant_id": "00000000-0000-4000-8000-000000000001",
  "site_id": "00000000-0000-4000-8000-000000000002",
  "id": "00000000-0000-4000-8000-000000000003",
  "label": "West",
  "interval": 60,
  "digest": "REPLACE_WITH_SHA256_HEX",
  "checks": ["example"]
}]
```

3. Install a trusted Nagios plugin package. Use a root-owned plugin directory and configuration that the service account cannot modify. Give the account read access to the token and a private writable state directory. Plugins run as that same user and must be trusted with its files. Keep secrets out of arguments and output. Use a dedicated restricted service or container. The runner itself is not a sandbox.

```json
{
  "origin": "https://tod.example.net",
  "id": "00000000-0000-4000-8000-000000000003",
  "token_file": "/etc/tod/agent.token",
  "plugin_dir": "/usr/lib/nagios/plugins",
  "state_dir": "/var/lib/tod-agent",
  "interval": 60,
  "timeout": 10,
  "checks": {"example": ["/usr/lib/nagios/plugins/check_dummy", "0", "Lab OK"]}
}
```

4. Add `ca_file` for a private CA. Run `tod-agent /etc/tod/agent.json --once` as the agent account. Check **Devices → Connected services → Remote checks**. Omit `--once` for continuous polling under a service supervisor. Remove the API entry to revoke delivery. Stop the agent separately to stop local execution. Use a new ID for a different site.

### File-managed behavior

One plugin runs at a time. Allow 1–100 checks, a 1–60 second timeout and a 30–3600 second interval. Budget for all checks to finish each cycle. After three missed intervals results show as stale. The runner maps 0/1/2/3 to OK/WARNING/CRITICAL/UNKNOWN. Timeouts, invalid exits and output over 8 KiB become UNKNOWN. It retains up to 1,024 characters of text and 2,048 of raw performance data. A service failure does not mark the router offline.

The agent uses the same [offline buffer](#offline-buffer) and retries oldest first. Batches go to `POST /api/remote-checks/{agent_id}`. The API accepts only configured names, scopes results to its own binding, ignores duplicates and expires readings after seven days. Keep clocks synchronized. Invalid submissions block replay until corrected. Use the managed workflow above for wizard enrollment and SNMP. Plugin performance output remains raw text.
