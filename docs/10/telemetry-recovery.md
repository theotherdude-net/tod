# Telemetry storage and recovery

Schema 068 adds storage only. Installing the migration opens no port. The collector has no database account. The API uses the existing service login for ingestion and the tenant session for operator reads.

The PostgreSQL dump includes committed events (`telemetry_events`), source assignments (`telemetry_bindings`), retention settings and counters (`telemetry_retention`, `telemetry_usage`), unmatched sender metadata (`telemetry_unmatched`) and last reported collector state (`collector_health`). It excludes network packets, uncommitted events and pending broker messages.

Schema 069 adds `mib_names`, the names the bundled MIB files give to trap and variable OIDs. It holds no customer data. The migration loads it from `backend/mibs/names.json`, the application only reads it, and a restore brings it back with the rest of the dump. Five bundled MIB files (DISMAN-EVENT-MIB, IP-MIB, RFC1213-MIB, TCP-MIB, UDP-MIB) import modules that are not bundled and contribute no names.

Schema 070 adds `flow_minutes` and `flow_exporters`, which hold stored traffic flows and what each exporter reported. Schema 071 adds `flow_interfaces`, the link between flow interface numbers and interface names. They are in the same database and the same dump. Downgrading either schema drops its tables.

Keep ingestion off during recovery. Restore into isolation with matching database and extension versions. Check the migration revision and compare event counts, timestamps and IDs for each organization. Verify that an operator cannot read another organization's data. Confirm site and device assignments, current revocations, retention and storage limits before accepting any traffic. A restored heartbeat is historical. Reconcile pending deliveries separately and record missing or uncertain intervals.

Deleting a device removes its assignment. Previously committed events keep their organization and lose the device reference. Deleting an organization removes its telemetry. A schema downgrade drops all six tables. To preserve data, stop ingestion, account for pending deliveries, keep a verified copy of the current database and restore the pre-upgrade backup with the matching application version in isolation.

## Retention

Cleanup starts about 30 seconds after the API starts and normally runs hourly. Stored events and check results still expire when the collector is off. Keep `TOD_COLLECTOR` consistent across API workers.

Syslog and trap records expire by UTC receipt time. Each organization has a separate allowance for each source. The defaults are 30 days and 2 GiB per source. Valid retention periods range from 1 to 90 days. Account for indexes, transaction logs, queues, backups and free space separately. The hourly allowance check can lag incoming data.

After age expiry, an over-limit source loses its oldest UTC day first. The history gap records the day, source and number of removed rows. A partially removed day resumes from its saved cutoff. One worker at a time deletes at most 10,000 records per transaction and stops each run after 60 seconds. Each organization and source gets a turn before a busy source gets another batch. If work remains, cleanup resumes after 15 seconds. Previously committed batches remain in effect after interruption. Only whole chunks older than 90 days qualify for removal.

Before shortening retention or reducing an allowance, verify the organization, source and backups. Increasing a limit later cannot recover deleted records.

## Collector control and broker permissions

Enabling `TOD_COLLECTOR` also starts API control for the single collector named `main`. Keep this setting off unless the broker and collector are configured together. One API worker holds a database session for change notifications. It sends the current assignments on change and every 30 seconds. They expire in 60 seconds. Keep clocks synchronized. More than 4,096 active assignments or a snapshot over 900 KiB suspends all assignments. Reduce the assignment set before retrying.

The optional broker configuration starts with no event grants. For each assignment change, run `python -m app.collector_grants` in the API environment. It reads the enabled assignments and prints a candidate `collector-grants.conf`. Keep this file private. Verify the tenant and binding IDs, validate the broker configuration with the candidate, then install the file alongside `collector.conf` and reload NATS. Check that removed subjects are denied and retained subjects still work. The API cannot reload the broker. Database changes alone leave the old broker permissions in force until reload. If reload fails, keep collection suspended. Regenerate grants from the verified current assignments after a restore.

The three file-backed queues have a combined message limit of 1,280 MiB before storage overhead. Each subject holds at most 1,000 pending messages for up to 24 hours. The broker rejects new messages at capacity. Acknowledgment releases space. Restoring PostgreSQL does not restore pending deliveries.

The API checks for missing heartbeats every 30 seconds. After 90 seconds of silence it records a gap with an unknown count. A restart or skipped report can also produce an unknown interval. These intervals describe missing evidence. They cannot measure UDP network loss. Unmatched diagnostics retain at most 4,096 address, listener and reason combinations for 24 hours while control is running.

The existing API metrics endpoint exposes `tod_collector_dropped_total` by source and reason after the first committed loss. Sum across workers. Retries of the same report do not increment it. Worker restarts reset counters. Use the database for historical gaps. Addresses and binding IDs never appear as labels.
