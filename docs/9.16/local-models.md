# Local evidence and model access

The TOD API image includes RKS for evidence search. Polling and ordinary history reads do not require a model or a working search process. The optional companion reads one organization per profile. It runs on the operator’s machine and offers seven read-only MCP tools over standard input and output. It runs without a web server. Local inference is opt-in.

## Install and connect

Use a 9.16 API, Rust with Cargo and Python 3.11 or newer. From the repository root, install the CLI and companion into a dedicated environment. Omit the MCP extra for JSON and Markdown only.

```sh
python3 -m venv ~/.venvs/tod
. ~/.venvs/tod/bin/activate
python -m pip install './local-agent[mcp]'
cargo install --locked --path terminal
```

Create a short-lived key for one organization with only `devices:read` and `alerts:read`. Never use a firmware key for a model. Store the key alone in a private file, mode 0600. Keep the profile, journal and key outside the checkout. Configure the HTTPS origin and organization UUID. Use an absolute `--ca-file` for a private CA. There is no RKS installation step. Older profiles can omit their rks path. TOD ignores it. Search uses a private, temporary index on the API host.

```sh
umask 077
profile="$HOME/.config/tod/office.json"
tod agent setup --config "$profile" --origin https://tod.example.org \
  --tenant "$TENANT_ID" --key-file "$HOME/.config/tod/office.key"
tod context inventory --config "$profile" --page 1 --limit 10
tod context topology --config "$profile"
tod context alerts --config "$profile" --markdown
tod context history --config "$profile" --device "$DEVICE_ID"
tod context incident --config "$profile" --device "$DEVICE_ID" --term offline
tod context memory --config "$profile" --term firmware
```

Setup checks live access, creates a new profile and prints a client configuration containing its path. The key stays in its own file. A desktop client must have both `tod` and `tod-local` on PATH. Alternatively set the client command directly to the absolute path of the virtual environment’s `tod-local`. Use arguments `["agent","serve","--config","/absolute/path/to/office.json"]`. Each ordinary `agent serve` session belongs to one organization. No tool accepts a host, key, tenant, shell command or file path. Keep separate customer sessions and model conversations. For approved comparisons, use a separate [MSP session](#msp-site-grants).

## Check a device before diagnosing it

Run the read-only companion with the same profile used for inventory. The first command works without a model. The second uses an existing MLX installation and local weights on the operator’s Mac. Use trusted paths. The CLI never downloads a model.

```sh
tod-local diagnose "$DEVICE_ID" --config "$profile"
tod-local diagnose "$DEVICE_ID" --config "$profile" \
  --mlx-python "$MLX_PYTHON" --model-dir "$LOCAL_MODEL_DIRECTORY"
```

For an MCP client, ask it to call `incident_summary` with the device UUID and `assess_current=true`. Read `diagnostic.assessment` and cite the matching timestamps and sources. Keep an unknown result unknown. The tool returns the evidence check directly. The optional MLX cross-check runs only in the CLI. Other MCP clients control their own final wording. MSP site grants only authorize filtered historical searches. They cannot establish current device coverage.

- **Observed** describes reported facts such as an identity change or a firing resource threshold. A threshold alone does not establish overload.
- **Likely** describes a pattern. If a device and its recorded upstream are both offline, check the upstream first. The relationship alone does not establish a cause.
- **Insufficient** means the observations cannot support a single finding. Check the polling agent, timestamps and competing alerts before acting.

TOD uses device status and up to 50 firing alerts. The observation window is five minutes. A recent offline alert may corroborate an offline record when last contact is older. Active monitoring gaps still block classification even when they began earlier. Missing, conflicting, stale or incomplete evidence can produce an unknown result. The topology check follows one explicitly directed upstream link. Shared subnets do not establish direction. TOD makes no new network probes or configuration changes.

For current checks the companion recognizes exact metric identifiers, including native resource, offline and identity events. Detailed diagnoses such as DNS failure with working IP connectivity require corresponding structured observations (`dns_timeout` and `external_ip_ok`). The synthetic examples do not install those checks. Unrecognized metric names and free-form messages cannot establish a diagnosis.

When a recognized incident term is available, the companion searches the selected device through RKS and returns up to 20 related records, including linked resolutions when available. Read `history_more` and `history_gaps` before assuming the history is complete. Prior fixes and operator text stay separate from current observations. Keep this output private.

MLX receives only fixed choices and recognized signal names. The worker runs with networking denied and a 60-second response timeout per attempt. TOD checks the selected number against the evidence rules, retries one malformed or unsupported choice with a shorter set of signals, then retains the deterministic finding if verification fails. A timeout or worker failure skips the retry. `model_verified` indicates agreement. `attempts=0` means the model was not asked. No generated text is executed or used as evidence.

## Review an incident opening

Find the device and alert UUIDs with `tod-local context alerts --config "$profile"`. Use the original alert rather than its back-online notification. To review an earlier incident, run

```sh
tod-local diagnose "$DEVICE_ID" --alert "$ALERT_ID" --config "$profile"
tod-local diagnose "$DEVICE_ID" --alert "$ALERT_ID" --config "$profile" \
  --mlx-python "$MLX_PYTHON" --model-dir "$LOCAL_MODEL_DIRECTORY"
```

An ordinary MCP client can call `incident_summary` with `device` and `alert_id`. With no alert ID, a current check automatically includes the opening of the newest supported firing alert on the first page. Compare `opening.assessment` with the current `assessment`. A past failure can coexist with a healthy device now.

- **Scope.** For device-offline alerts, TOD counts distinct devices in the organization that raised the same type of alert in a 60-second window ending one second after the alert began, or now if earlier. The count excludes zero-duration recovery records. For remote SNMP it counts only checks on the same agent. The count describes alerts in that window. It cannot establish a common cause.
- **Monitoring path.** A remote SNMP failure alongside a device health sample within 60 seconds is a check failure with recent health evidence. Without a recent sample, reachability remains uncertain. Neither result proves a power failure. The API includes the most recent device health and remote SNMP timestamps in the preceding five minutes when available.
- **Timing.** TOD flags scheduled maintenance covering the device, a firmware job in progress at alert start, and a nonempty configuration difference recorded from five minutes before the alert through the cutoff. A backup alone does not count as a change. Maintenance windows created or edited after the cutoff are excluded. Deleted or edited schedules can leave gaps. These are correlations only.
- **Explanation.** MLX receives the alert family, count, recent health indicator and timing categories. It can select among short, prewritten explanations. TOD checks the choice against the evidence and retries once with fewer choices. If the model misses twice or is unavailable, TOD supplies the verified explanation. The opening always leaves the root cause unknown. The model cannot change the count, invent a fix or read resolution text through this prompt.

The incident endpoint covers offline and remote SNMP starts in the last 30 days. Other alerts continue to use the current evidence checks. Use a 9.16 server and companion containing both updated routes. The client requires `devices:read` and `alerts:read`. Site-only MSP grants do not authorize these reads.

## Build a resolution library

After confirming that a device recovered, open its recovered alert in **Alerts → History**. In team notes, describe what you verified, omit secrets, and select **I verified this resolution**. To publish the fix to authorized readers in this organization, also select **Include in API evidence and local model searches for this organization**. Save the team note. Leave sharing unchecked for a team-only report.

```sh
tod-local context resolutions --config "$profile" --term "cable"
tod-local context resolutions --config "$profile" --term "remote_snmp" --device "$DEVICE_ID"
```

MCP clients can use `memory` with `resolutions_only=true` and a literal term. Use `team_resolution` to browse the authorized window. The library searches up to 200 recent verified, shared resolution notes from recovered incidents in 30 days. Device filtering takes place before the limit. Each result links to its evidence record. Deleting the note removes it from subsequent queries.

The opening review can show up to five earlier shared resolutions for the same alert family across the organization. Only reports recorded by the incident start are eligible. `more` flags a truncated window. Compare the device and circumstances before reusing a fix. If RKS is unavailable, the opening retains its measured facts and flags `library_unavailable`. Direct search reports an error. No generated answer is added to the library.

## MSP site grants

Use a dedicated local conversation for authorized MSP comparisons. Each customer administrator issues a separate expiring key per site. A key stays bound to its organization. The companion collects separate results and keeps them grouped by alias, organization and site.

1. Assign the intended devices to a TOD site. In **Settings → API Keys → Create API Key**, name the recipient, select **Grant MSP evidence access to one site**, choose the site and set a future expiry date (midnight UTC). The API accepts `scopes: ["msp:evidence"]`, `msp_site_id` and `expires_at`. Other scopes cannot be combined with this grant.
2. Deliver the key once through your approved secure channel. Keep each key and the following JSON file private to the operator (mode 0600). Use the actual organization and site UUIDs and absolute file paths. Add `ca_file` for a private CA. Use neutral aliases without customer names.
3. Start a separate MCP stdio process with `tod-local agent msp --config /absolute/path/to/grants.json`. The existing seven tools remain in ordinary sessions only.

```json
{
  "grants": {
    "north": {
      "origin": "https://tod.example.org",
      "tenant": "00000000-0000-4000-8000-000000000001",
      "site": "00000000-0000-4000-8000-000000000002",
      "key_file": "/private/tod/north.key"
    },
    "south": {
      "origin": "https://tod.example.org",
      "tenant": "00000000-0000-4000-8000-000000000003",
      "site": "00000000-0000-4000-8000-000000000004",
      "key_file": "/private/tod/south.key"
    }
  }
}
```

`site_aliases` lists configured aliases, up to 50. Listing an alias does not confirm access. Call `site_evidence` with `{"sites":["north","south"],"term":"alert"}`. Explicitly select one to five sites. Each receives the same literal term, so use generic terms and keep customer details out of the query. A rejected or unavailable site fails the combined call without returning partial results. A successful empty search cannot establish health.

TOD applies current site membership before indexing. A newly assigned device brings its recent history with it. Removing it ends access on subsequent reads. Review site moves accordingly. The grant covers redacted operational events, configuration change categories and counts, firmware and dependency history. Private journals, all incident notes, raw configuration and out-of-site parent identities are excluded. RKS searches the latest 200 eligible events from 30 days per site. At most 20 matches return per site. Check `more` for incomplete coverage and cite each source with its timestamp. Source URLs require the corresponding grant.

To end access, revoke the key under **API Keys**. Remove its alias and private file from the companion too. Existing transcripts may retain earlier results. A revoked key can no longer fetch new data even from a running MCP session.

## What comes back

| Tool | Evidence |
| --- | --- |
| inventory | Device identity, reported versions, status and last contact |
| topology | Known edges and endpoint names. An absent edge can mean incomplete discovery |
| alerts | Severity, metric, status and times without message bodies |
| change_history | Recent incident and recovery events, line counts, backup runs, dependency edits and firmware jobs |
| incident_summary | Counts on the returned page. Set `assess_current=true` for a current device check and related history |
| incident_review | Device UUID and search term. Links firing, recovery and shared reports by alert ID. Includes configuration counts, firmware jobs and private journal entries within one hour of firing or recovery as context. Proximity cannot establish cause. |
| memory | Literal search of recent authorized events and local operator records |

Results include retrieval time, source, page, continuation flag and limitations. Use 1–50 rows per page. The optional device filter is a device UUID. `GET /api/tenants/{tenant_id}/evidence` requires both scopes, records an evidence read in the audit log and supports limit, offset, device_id and record_id. It excludes configuration contents and alert descriptions. Source links require authorized access. Recovery and firing can share an alert ID. The event type distinguishes them.

## Team notes and resolutions

Open **Alerts → Active** or alert history and expand **Incident notes** on a device alert. Operators can save one line of up to 500 characters. After recovery they can mark a resolution they verified. This is a technician's report. Recovery alone does not establish what fixed the problem. Authors and administrators can remove notes. The panel shows the latest 50.

Notes stay in the organization by default. The optional evidence checkbox makes the report readable to anyone in the organization with both evidence read scopes, including connected tools. Never include secrets, personal information or raw configurations. Deletion removes it from future reads. Existing exports or transcripts can retain copies.

## Terminal history

In the SSH TUI, **3** opens organization history and **H** opens the selected device’s history from the fleet or firing alerts. Press **/** to search, **Enter** to follow the selected record ID, **A** for all recent events, **R** to refresh, and **Esc** to return. Arrows select rows and scroll long details. The same read scopes apply. No separate RKS login is needed. Both Beacon and Sonar use the gateway's organization.

## Operator journal

Only the human CLI can add notes, attest resolutions, capture a topology snapshot or remove a journal entry. Review text before saving. The basic sensitive-word filter cannot detect every secret. Never enter credentials, raw configurations or customer personal data.

```sh
tod agent record --config "$profile" "$DEVICE_ID"
tod agent record --config "$profile" "$DEVICE_ID" --resolution
tod agent capture --config "$profile"
tod agent forget --config "$profile" "$ENTRY_ID"
```

Record reads a single line from standard input and prints an entry ID. Capture records changed outgoing graph edges and explicitly identified upstream devices when run. An outgoing edge alone does not imply routing direction. Only recorded dependencies, WireGuard routes and controller uplinks provide direction. Older captures and older APIs may lack upstream information. Device-specific reads recheck endpoint visibility before showing links. It does not continuously record topology. The journal is local SQLite, partitioned by origin, organization and key, with 30-day cleanup on open. Protect the disk. Key rotation starts a new journal. Revocation prevents live retrieval but does not erase local files or an existing model transcript. Retire old journal files under your local retention policy.

Search rechecks API access and device visibility before using up to 200 recent server events and 200 journal entries. The companion posts the operator’s term and optional device UUID to `/api/tenants/{tenant_id}/evidence/search`. Both read scopes are required. The response contains the authorized 30-day window and zero-based match indexes. RKS runs through its public JSON v1 API. Each request gets a disposable database and vault, preferably in Linux shared memory. Search checks the returned matches against authorized rows. A failed search reports an error. Private journal records are matched separately on the operator’s machine and never uploaded by this command. A connected MCP client can see the resulting matches. Never put secrets in a query. Search is bounded and cannot establish that an incident never happened. Model responses are untrusted. Check dates, gaps and source records before acting.

## Choosing a local model

- **LM Studio** — use the setup output in an MCP-capable client with a local tool-capable model. Confirm the client launches the companion in the intended environment.
- **Ollama or MLX** — select the local model in a compatible MCP host. Configure the same stdio server there. For clients without tools, review `tod context history --config "$profile" --limit 10 --markdown` before sharing it with the local model.
- **Apple Intelligence** — on an eligible Mac with macOS 26 or newer and the on-device model ready, try the [Foundation Models](https://developer.apple.com/documentation/foundationmodels/generating-content-and-performing-tasks-with-foundation-models) example below. It requires a Swift SDK with FoundationModels and the companion’s Python environment.

```sh
swiftc -swift-version 6 -parse-as-library -target arm64-apple-macosx26.0 \
  local-agent/examples/AppleFirmware.swift -o "$VIRTUAL_ENV/bin/apple-firmware"
python local-agent/examples/apple_client.py "$VIRTUAL_ENV/bin/apple-firmware" \
  7.25.3 tod agent serve --config "$profile"
```

This example asks about completed jobs in the search window. A native Swift tool requests only the chosen release through MCP. Only matching device names and the release go to the model. The client rejects mismatched counts or names and attaches source links itself. It supports up to 20 matching jobs. An installed version alone does not prove that TOD ran an upgrade.


## Verify an incident with a Mac model

The example requests an exact incident through MCP. It passes only the event labels to inference and checks the answer against those labels. Missing recovery means unknown. Models cannot choose a host or perform a write. Keep the raw evidence file private and remove it after use.

```sh
umask 077
events=$(mktemp)
python local-agent/examples/incident_client.py "$DEVICE_ID" "$ALERT_ID" tod agent serve --config "$profile" > "$events"
swiftc -swift-version 6 -parse-as-library -target arm64-apple-macosx26.0 local-agent/examples/AppleRecovery.swift -o "$VIRTUAL_ENV/bin/apple-recovery"
python local-agent/examples/check_recovery.py apple "$VIRTUAL_ENV/bin/apple-recovery" < "$events"
```

To test another local runtime, replace the final two arguments after the script name. Use `mlx /absolute/path/to/local/weights` in an environment with mlx-lm, `ollama LOCAL_MODEL` with a local instruction model on loopback port 19436, or `lmstudio LOCAL_MODEL` with Mistral Instruct on loopback port 19435. Disable cloud routing. The LM Studio example uses Mistral's instruction format to extract the last status. The host derives recovery from that status. A rejected or malformed answer must never drive an action.
