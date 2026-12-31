# Import from The Dude

[Open a Dude database export in TOD](#import-a-full-the-dude-database) for maps, links and probe definitions. You can use the same file for a separate device import. If you only have a CSV, use the device preview below.

## Preview a device list from The Dude

Build the terminal tool from the source directory with Rust and Cargo. Put the resulting `terminal/target/release/tod` on your PATH.

```sh
cargo build --locked --release --manifest-path terminal/Cargo.toml
```

Export the device list as a UTF-8 comma-separated CSV. Use a sanitized export containing only device names and individual IPv4 addresses. The parser accepts up to 500 devices and 2 MiB per batch. Empty names, invalid addresses and repeated names or addresses fail the batch. Extra columns are ignored. Only map trusted name and address columns.

```csv
Name,Address
Quarry AP,192.0.2.10
Core,192.0.2.1
```

Use the destination organization UUID shown under **Add Device → Add Multiple → The Dude import**. Run this in a private directory outside your checkout. The JSON contains inventory information.

```sh
umask 077
tod preview devices.csv --tenant "$ORG_ID" > review.json
```

Specify alternate headers with `--name Device --address IP`. For optional RKS staging, provide the absolute path to a trusted RKS executable supporting the version 1 JSON API. Remove `--search` to include the entire batch.

```sh
tod preview devices.csv --tenant "$ORG_ID" --rks /opt/rks/bin/rks --search Quarry > selected.json
```

If a sanitized CSV includes a dependency column, pass `--upstream Parent` to use the column named Parent. Each cell must be blank or contain one upstream IPv4 address in the same batch. Parent rows may follow children. The parser rejects loops, self-references and missing parents before staging. This is a dependency tree, separate from general map links. A filtered preview can reference a parent outside the selection. Bulk Add displays these hints for review and sends only names and IPs. Confirm dependencies separately in Fleet Health.

Each RKS run creates a fresh temporary database and notes directory, inserts records keyed by IP within that batch, verifies every row and optionally filters by name or address. The temporary directory is removed on normal exit. No personal Brain or shared RKS service is needed. RKS search here uses structured records and excludes the wildcard characters `%` and `_`.

1. Choose RouterOS or SNMP in **Add Device**, then **Add Multiple**. Use separate batches for different device credentials or device types.
2. Open the JSON preview. The browser checks its organization and compares names and addresses with existing devices. The license estimate adds selected rows to the current **installation-wide** count. It assumes every selected device succeeds. Warnings for unavailable or invalid license information and projected overages are advisory. An unlimited license has no device ceiling. Managing customer networks requires an MSP license at any device count. Hosted resale and ISP subscriber access are prohibited. An active MSP license allows up to two named IT staff per customer, restricted to their own organization. These checks are a snapshot. Review the provenance and every target before sharing credentials with a device.
3. Select eligible rows and an appropriate device credential. No rows are preselected. **Add** submits the selection through the existing Bulk Add API and can initiate network contact and monitoring.
4. Review per-device results. Successful additions persist if other rows fail. Reopen a preview to check inventory again before retrying. Remove source and preview files when finished.

Bulk Add transfers device names and IPv4 addresses. There is no automatic rollback. Use the separate topology workflow below for maps and monitoring definitions.

## Import a full The Dude database

This experimental reader was tested with a RouterOS 7.23.7 Dude export containing a gzip tar archive, a standalone SQLite user version 2 database and M2 objects. Other releases and object variants are unverified. Use a trusted copy of a Dude database export. RouterOS configuration scripts and ordinary router backups are different formats.

### Prepare the layout in TOD

1. Choose the destination organization. As an organization administrator, open **Network → Topology → Discovery & Dude maps → The Dude maps**.
2. Select **Open Dude export**. Choose the original database export, even if it has no filename extension. It can contain credentials. Your browser reads the archive on this device and discards its working copy when preparation ends. Keep the original private.
3. Check the counts. Under **Review the layout data**, check names, addresses and monitoring definitions. Choose **Download layout JSON** if you need a local copy. **Discard file** clears this review without sending it to TOD.
4. Choose **Preview maps** to send the prepared layout to TOD for validation. Check the maps, links, submaps and service assignments. Choose **Discard preview** to leave the stored layout alone.
5. Choose **Save import**, or **Replace saved import** to replace the organization’s single saved layout. Organization viewers can see the result. Positions are diagram coordinates. Links imply no upstream dependency.

The import leaves devices and notifications inactive. For directly reachable devices, choose **Add Device → Add Multiple → The Dude import → Open Dude export**. Select the same original file and review device names and IPv4 addresses. No rows are selected automatically. Choose the correct device type and credentials before adding any devices. You can also open a previously prepared devices JSON file.

For remote devices use [downstream monitoring](../9.15/README.md#downstream-monitoring) or a [remote poller](remote-agent.md). Check routing, authorization and credentials first. Import creates no routes. Existing readings appear on exact organization, hostname and IP matches. A missing reading does not establish that a service is down.

### Supported exports

The browser loads its bundled SQLite reader in a worker only when you choose **Open Dude export**. It needs a browser with gzip decompression support. Preparation stops after 30 seconds. Use a standalone snapshot in a standard tar archive with a regular root `dude.db` file. The reader rejects links, extended tar headers and pending journals. Archives are limited to 64 MiB compressed and expanded, 4,096 members and 50,000 objects. Each device needs a single IPv4 address. A layout can contain at most 500 devices and occupy 2 MiB. Unknown fields in JSON and broken references fail validation.

Both converters omit credential fields, communities, notification destinations, message bodies, scripts, labels, tool commands, files and history. Names and IPs are still sensitive. Review them before sharing a layout.

### Optional command-line conversion

Use this path if your browser cannot prepare the file. Open **Organization ID for the command-line converter** on **The Dude maps**. With Python 3.12+ and SQLite deserialize support, run the converter locally from the checkout root. Use a private directory outside the checkout. Replace the paths and example ID.

```sh
umask 077
tenant=00000000-0000-4000-8000-000000000001
python3 scripts/dude_export.py /private/path/backup --tenant "$tenant" > /private/path/layout.json
python3 scripts/dude_export.py /private/path/backup --tenant "$tenant" --devices-only > /private/path/devices.json
```

Choose **Open layout JSON** on **The Dude maps** to preview the layout, or **Open devices JSON** in **Add Multiple** for device selection. Keep both files private.

### Probe and alert compatibility

The importer stores selected configuration fields. It never starts source checks, sends notifications or executes scripts. The source enabled state and retry settings describe The Dude. They do not change TOD polling. Link interface indexes do not transfer traffic history.

| Source | TOD behavior |
| --- | --- |
| Built-in CPU, memory and disk function probes | Exact availability, error and value expression triples map to TOD metric names. CPU and memory can show existing readings. |
| Ping and system uptime OID | Show TOD status and device uptime when available. These differ from ping replies and SNMP agent uptime. |
| TCP, custom SNMP, protocol dialogues and unsupported expressions | Review names, ports, OIDs and assignments. Rebuild conditions manually. |
| Email, logging, popup, flash and beep | Review definitions, map associations and transitions. Configure trusted delivery channels in TOD separately. |
| RouterOS commands, indirect calls and other Dude functions | No execution or source transfer. Unrecognized function probes require manual review. |

For a saved map, expand **Service assignments**. For an enabled, matched CPU, memory or disk service on the selected map, choose **Adapt for Alerts**. Enter a new warning threshold in percent and optionally choose an existing TOD channel. The rule uses the map retry count as consecutive TOD polls. Review the disabled rule in Alerts before enabling. This new threshold changes the semantics of an availability check. Changing the saved layout does not remove independently created rules. Repeated layout saves do not create rules.

To retest the original nine-device lab fixture privately, set `TOD_DUDE_TEST_ARCHIVE` to its local path and run `python -m pytest tests/unit/test_dude_export.py` from the backend environment. Remove temporary copies after testing.
