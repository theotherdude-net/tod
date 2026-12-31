# Remote polling agent

The [Rust agent](../../remote-agent/) runs under an unprivileged account on Linux or macOS. Each site needs outbound HTTPS to TOD and local access to its approved targets. The executable includes native SNMPv3 and v2c, SQLite and TLS. Only optional Nagios checks need separately installed programs. Apply migrations through 055 first. The host administrator controls the plugins and all arguments. TOD assigns names and device addresses. The host independently approves what runs. No inbound listener, shell command field, plugin uploads or Nagios configuration imports.

## Build and upgrade

Use Rust 1.94 or later, Cargo and a C compiler for the bundled SQLite build. From the checkout, build for the agent host and install the binary as an administrator. Keep it outside the writable state directory.

```sh
cd remote-agent
cargo test --locked
cargo build --release --locked
install -m 0755 target/release/tod-agent /usr/local/bin/tod-agent
```

For an existing Python installation, stop the old service first. Back up the state directory, configuration and token privately. Keep the original agent ID, origin, token path and SQLite directory. The binary reads both existing queue formats. Check the profile directives below, make the state directory 0700 and the token and SNMP files 0600. Update the service command to `tod-agent /etc/tod/agent.json`. Run it once with `--once` before restarting continuous collection. Existing enrollments need no new pairing code. Run only one process per ID.

## Enroll from Integrations

1. In TOD, select an organization and open **Integrations → Enroll agent** as an organization administrator. Use HTTPS or a localhost tunnel for this step. The agent always requires an HTTPS origin with a trusted certificate. A private CA can be supplied with an absolute `ca_file` path.
2. Enter a site label and interval (30–3,600 seconds). Select up to 100 existing devices, including reviewed Dude imports, and up to 100 locally defined Nagios check names. You can start empty. Choose **Generate pairing code**. Save the JSON template on the host. Use **Copy code** at the top of the dialog, then paste the code at the pairing prompt within ten minutes and press Return. The terminal hides your input. The code disappears when the dialog closes or TOD confirms pairing. Revoke and enroll again if it is lost.
3. Make the state directory private to the service account (0700). Keep agent code and configuration administrator-managed. Use a new token path for each enrollment. Example configuration follows.

```json
{
  "managed": true,
  "id": "00000000-0000-4000-8000-000000000003",
  "origin": "https://tod.example.org",
  "state_dir": "/var/lib/tod-agent",
  "token_file": "/var/lib/tod-agent/token",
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

5. As the service account, run the following commands. Pair once. Run the last command under your service manager after the first test succeeds.

```sh
tod-agent agent.json --pair
tod-agent agent.json --once
tod-agent agent.json
```

6. Check **Integrations → Remote agents** for contact, queue depth, drops and per-task results. **Assignments** replaces the list. **Add remote device** creates a monitoring-only inventory entry for an address not already in the organization. Add that address on the host too and restart the process after local changes. Changing a device IP suspends the old mapping until reviewed. Inventory, graphs and alert history remain available after revocation.

### Verify a deployment

For RouterOS, check the installed version before choosing an authentication algorithm. [RouterOS 7.25](https://download.mikrotik.com/routeros/7.25/CHANGELOG) added SHA-2 for SNMPv3. Match RouterOS `SHA256` with `defAuthType SHA-256` and AES-128 with `defPrivType AES`. Existing SHA-1 users keep their settings after a firmware upgrade until explicitly changed. To migrate, verify a backup first, update a single dedicated read-only user and its local profile together, then confirm fresh readings before changing more devices.

Each UDP request has a two-second timeout and one retry. Allow extra time for SNMPv3 discovery and each group of six interfaces. Check that a full cycle fits the configured interval, especially across a VPN.

Use `tod-agent agent.json --once` for a single cycle. A zero exit status confirms delivery, which may include an UNKNOWN reading. Check each device for OK and compare two successive counter samples. Exit 1 means pending delivery or a local error. Exit 2 indicates rejected agent authorization. For unattended enrollment, supply the one-time code via a protected pipe with `--pair --code-stdin`. Use the normal hidden prompt for interactive setup.

For a source checkout, the optional hardware test takes a file containing just the address-to-profile object from the `snmp` field. It polls only those approved devices, requires a matching counter pair for every configured port and does not send data to TOD.

```sh
TOD_TEST_TARGETS=/etc/tod/targets.json cargo test --locked --release live_profiles -- --ignored
```

### Delivery and outages

Under **Integrations → Remote agents**, connected, offline and pending agents stay visible. Expand **Show revoked and expired agents** to see previous enrollments and their last contact. Results expire after seven days. Enrollment records remain available.

The agent sends HTTPS POST requests to `/api/agents/{id}/pair`, `/heartbeat` and `/results` under the same agent path. Preserve the Authorization header in the reverse proxy. TOD stores only credential digests. A revoked credential stops uploads immediately. A disconnected worker can continue locally cached checks until it contacts TOD. Stop the service on the host to halt collection immediately.

Keep clocks synchronized. The local SQLite queue holds the newest 2,000 records. Protect the state directory because plugin output and pending samples are stored there. The agent retries oldest first. TOD ignores duplicate, unassigned and older-than-seven-day results. Replayed history older than three intervals does not change current alerts. Budget enough time for sequential polls. Three missed intervals mark an agent offline. When devices are assigned, one agent outage event is attached to a representative device. Plugin failures and missing SNMP responses also appear in Active Alerts. A plugin-only agent without a device reports results on Integrations. These events do not provide separate notification routing.

## File-managed Nagios deployments

Existing file-managed agents continue using the following procedure. They appear under **Integrations → Remote checks**. Their credentials are managed in the server file.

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

4. Add `ca_file` for a private CA. Run `tod-agent /etc/tod/agent.json --once` as the agent account. Check **Devices → Manage inventory → Integrations → Remote checks**. Omit `--once` for continuous polling under a service supervisor. Remove the API entry to revoke delivery. Stop the agent separately to stop local execution. Use a new ID for a different site.

### File-managed behavior

One plugin runs at a time. Allow 1–100 checks, a 1–60 second timeout and a 30–3600 second interval. Budget for all checks to finish each cycle. After three missed intervals results show as stale. The runner maps 0/1/2/3 to OK/WARNING/CRITICAL/UNKNOWN. Timeouts, invalid exits and output over 8 KiB become UNKNOWN. It retains up to 1,024 characters of text and 2,048 of raw performance data. A service failure does not mark the router offline.

The agent queues the newest 2,000 observations in local SQLite and retries oldest first. Batches go to `POST /api/remote-checks/{agent_id}`. The API accepts only configured names, scopes results to its own binding, ignores duplicates and expires readings after seven days. Keep clocks synchronized. Invalid submissions block replay until corrected. Use the managed workflow above for wizard enrollment and SNMP. Plugin performance output remains raw text.
