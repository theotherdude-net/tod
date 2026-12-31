# RKS integration rules for TOD 9.16

TOD owns authorization, device identity, retention and incident semantics. PostgreSQL remains authoritative. The RKS process receives only a bounded projection already authorized by the evidence API. A search result can select rows from that projection. It cannot add a row or grant access.

* Use JSON API v1 over standard input and output. The adapter in `backend/app/services/rks_evidence.py` owns the fixed commands `table.create`, `record.insert` and `record.search`. Never accept an RKS command, database path, vault path or executable from a caller.
* Web, terminal and MCP clients consume the scoped TOD API. Do not link storage crates, open an RKS database, read another project's vault or import personal memory. Private journal text stays with the companion.
* Enforce both read scopes, tenant and device access before indexing. Audit the evidence read without terms or report bodies. Use fresh temporary storage for each request and remove it on exit. Keep search failure explicit. Ordinary monitoring must continue.
* Search covers up to 200 server events in 30 days. Match indexes refer only to that response. Treat technician text as untrusted. Do not infer a cause or an action from temporal proximity.
* Run `python3 scripts/check_rks_boundary.py`, the backend evidence tests, terminal tests and companion tests. Check tenant mismatch, deleted reports, revoked keys, incomplete history and timing on a full window. The script checks the package pin, direct terminal dependencies and method literals. Code review still needs to check data flow.

### Incident resolutions

`POST /api/tenants/{tenant_id}/evidence/resolutions/search` takes a literal term and optional device UUID. It returns matching rows only. `GET /api/tenants/{tenant_id}/evidence/incidents/{alert_id}` adds earlier same-family resolution examples to opening facts. Both require the ordinary device and alert read scopes. The server filters the authorized, shared, recovered records before building its temporary RKS index. Recheck visibility on each call. Report text never enters the built-in MLX prompt.

## Updating the packaged source

The API image builds the RKS CLI from a source-only archive of revision `0259e26b09e5e05dbcf188edd4330d07943c1d7a` (workspace metadata MIT). The archive contains the workspace manifests, active crate sources, schema and translations. It excludes plugins, runtime data and personal notes. Run the upstream `scripts/check_core_boundary.py` in the development checkout before updating. Reproduce the archive from that checkout with Bash and GNU gzip.

```sh
git archive 0259e26:rks Cargo.toml Cargo.lock \
  crates/{vault_watcher,index_engine,query_service,event_system,record_store,rks_core,rks_cli}/{src,Cargo.toml} \
  schema i18n | gzip -n > rks-0259e26.tar.gz
```

Review the archive and upstream notices, pin its SHA-256 in `infrastructure/docker/Dockerfile.api` and build with the locked dependency set on each release architecture. Never distribute a developer database.

## Local verification

Run `python -m tests.isolated.rks_load` in the API environment with RKS installed. Each of four concurrent sessions creates transaction-local PostgreSQL tables for 1,000 devices, alerts, recoveries, shared resolutions, unshared notes and unrelated events. The test calls the handler directly with a synthetic identity and a mock audit writer. It checks the organization window and selected devices including the last device, then rolls back.

On the development lab, 48 searches took a median 87 ms and p95 137 ms. A separate four-way test of the index alone, with 200 records per request, took 20–26 ms per query on shared memory and about 3.8 seconds on the container filesystem. Shared memory performance depends on the host. These measurements exclude network latency, authentication, rendering and polling.

## Docker installation and upgrade checks

Build from the 9.16 checkout. Use a new local tag to avoid replacing a release image. The Rust builder checks the source digest and compiles the locked CLI. The runtime includes the CLI at `/usr/local/bin/rks`. No host RKS installation, separate search service or developer vault is needed.

```sh
python3 scripts/check_rks_boundary.py
docker build --no-cache -f infrastructure/docker/Dockerfile.api -t tod-api:916-test .
docker run --rm --network none -i tod-api:916-test python - < scripts/check_rks_image.py
docker run --rm --network none tod-api:916-test python -m pip check
```

Run the smoke check as the image's default user without mounts. It exercises matching and absent terms through the same Python adapter the server uses. Inspect `/usr/local/share/doc/rks/packages.txt` for the native Cargo dependency tree, including build dependencies. The adjacent directories contain crate notices, SQLite attribution, the RKS workspace manifest and Rust library notices. The inventory can include additional texts from dependency source packages. Review changes to licenses and attribution when updating the lockfile. File-presence checks alone cannot determine redistribution terms.

For an installation rehearsal, use disposable hosts or separate Compose projects with distinct container names, subnets, ports, OpenBao volumes and data directories. Never point the test projects at a running installation's data. Use the production Compose stack and local source images for API, migration, frontend, poller and WinBox worker. Set both migration and API to the same image ID. Version labels alone do not verify image contents.

1. For a fresh install, start with empty storage and newly generated credentials. Bootstrap OpenBao, run migrations, and verify the administrator login and API readiness. Add a synthetic device and a resolved alert.
2. For an upgrade, first start 9.15.4 at revision 051. Record the test administrator ID and create the same fixture before the upgrade. Back up the database and retain the environment, encryption material and persistent storage. Stop application writers. Run `python3 scripts/upgrade_env.py .env.prod` and start the new images against the retained data.
3. On both paths, confirm migration exit zero and a single `067` in `alembic_version`. Check the frontend, API readiness, poller and WinBox worker health. Sign in, search for the fixture metric through `POST /api/tenants/{tenant_id}/evidence/search` and confirm both the alert and recovery. An unrelated term should yield no matches.
4. Recreate the containers with storage retained. Check the same identity, search results and migration revision again. Run the isolated load fixture above only on a test stack. Repeat on each supported target architecture before release.

## What changed around an incident?

The evidence API and the SSH and MCP history views include redacted configuration and dependency events. For a configuration diff, `areas` lists distinct fixed categories derived from the parsed changes for that same organization, device and diff. Unknown sections become `other`. An empty list means no parsed categories were recorded. The index receives counts and categories only. Raw sections, values, summaries, commands and diff text stay out.

For a recorded dependency edit, `operation` is `assigned`, `cleared` or `unavailable`. An assignment includes the upstream UUID and its current hostname only while the upstream device still belongs to this organization. Earlier names and unrecorded controller changes cannot be reconstructed from these edits. Compare with current topology and any local captures. The incident review includes nearby dependency edits within an hour of firing or recovery. Timing alone cannot confirm a cause.
