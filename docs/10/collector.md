# Run the collector

The collector is the optional service that receives syslog, SNMP traps and traffic flows over UDP. It is off by default. This build parses syslog, SNMP v1 and v2c traps, and NetFlow version 5, NetFlow version 9, IPFIX and sFlow version 5. It has run on one real network, for syslog and flows. Traps and sFlow were tested in a lab only. Start with a few senders and check that each one arrives under the right device before adding the rest.

This page is for the system administrator who runs the collector and checks its isolation. Operators who send, read and keep logs, traps and flows use [receive logs and traps](logs-and-traps.md) and [traffic flows](traffic-flows.md).

## Turn the collector on

For a new production installation, answer **y** at **Receive syslog, SNMP traps and traffic flows?**. Pressing **Enter** leaves it off. For a fresh unattended installation, add `--collector-ip` followed by the server’s private IPv4 address.

For a running V10 server, sign in as the installer account. In the directory with `.env.prod`, run this command on its own.

```sh
python3 setup.py --collector
```

1. Enter a private IPv4 address on the Docker host that the routers can reach. Reserve loopback for local tests. Restrict the [UDP ports](#ports) to trusted senders on the upstream firewall.
2. Review the address and ports. Allow a short interruption while NATS, its readiness check and the API restart. Confirm with **y**. The command leaves the database, poller and `.env.prod` alone.
3. Choose one organization. Open **Settings → Connected services → Logs, traps and flows**. [Assign each sender](logs-and-traps.md#send-logs-and-traps-from-a-router), then [refresh broker permissions](telemetry-recovery.md#collector-control-and-broker-permissions) to allow storage. Check **Receiving** after a new event.

This path uses the standard production Compose files, with or without the build override. It requires the running installation’s local images and a Compose version that supports multiple environment files and `up --wait`. If setup reports a different project, image or overlay, keep your existing settings and use the manual procedure below. Never run fresh setup to repair an existing server.

### Restarts and upgrades

The installer keeps the private broker password, listener address and image selection in `.env.collector` and mounts `docker-data/collector/collector-grants.conf` read-only into NATS. Keep private backups of both files separately. The starter grants permit health reports and acknowledgments. Running `python3 setup.py --collector` again preserves the current grants and can restart a stopped collector.

Include the collector overlay, both environment files and the profile whenever you recreate services. Check the service list with this command. Use the same options with `up -d` for an ordinary restart. For a source build, put `-f docker-compose.build.yml` before the collector overlay.

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  -f docker-compose.collector.yml --env-file .env.prod \
  --env-file .env.collector --profile collector ps -a
```

### Manual setup

Use this path for custom Compose stacks. For the Helm chart see its own README.

You need four things before you start.

| Setting | What it is |
| --- | --- |
| `COLLECTOR_IMAGE` | The same locally built 10.0 poller image. The collector will not pull an image. |
| `NATS_COLLECTOR_PASSWORD` | A separate random password for the collector's own broker login |
| `COLLECTOR_HOST_IP` | One explicit IPv4 address on a restricted interface, where routers will send. Loopback is useful for isolated transport checks. Never use a wildcard. |
| `COLLECTOR_GRANTS_FILE` | Optional. The path of a private [grants file](telemetry-recovery.md#collector-control-and-broker-permissions). Without one the collector cannot publish events. |

1. Set these in the launch environment. Keep passwords out of shared environment files.
2. Add `docker-compose.collector.yml` after your existing development, production or staging files, and enable the `collector` profile with it. For a production installation the service list is checked like this:

   ```
   docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.collector.yml --env-file .env.prod --profile collector config --services
   ```

   The list must include `collector`. Avoid printing the full configuration with real credentials.
3. Start the installation with the same files and the profile. The overlay turns on the API's control task and changes the broker configuration, so both are recreated.
4. Open **Connected services**. A **Logs, traps and flows** section now appears for an organization administrator.
5. Have each sender assigned as described in [receive logs and traps](logs-and-traps.md#send-logs-and-traps-from-a-router).
6. After every change of assignments, update the broker grants. Run `python -m app.collector_grants` in the API environment, check the tenant and binding IDs it prints, install the result as the grants file beside `collector.conf` and reload NATS. The full procedure is under [collector control and broker permissions](telemetry-recovery.md#collector-control-and-broker-permissions). The API cannot reload the broker. Until the broker has the new grants, the collector cannot publish what a newly assigned sender sends.

### What you should see

- The source row for an assigned sender reads **Listening**, and **Receiving** after its next event.
- With the overlay and without a grants file, senders can be seen and assigned, and nothing they send is stored.

### When it does not work

| What you see | What it means |
| --- | --- |
| Compose stops with "Missing collector password", "Set COLLECTOR_IMAGE to the local poller image" or "Specify COLLECTOR_HOST_IP on a restricted network" | A required setting is not in the launch environment. |
| The section appears and no sender ever does | The overlay is on and the profile is not, so control runs without a collector. Or UDP does not reach the published ports. |
| Senders appear with a private bridge address | Docker replaced the sender address. See [Network and sender addresses](#network-and-sender-addresses). |
| A sender is assigned, the row stays on **Listening** and drops are counted with the reason "Could not be passed on for storage" (`publish_failed`) | The broker has no grant for that assignment. Do step 6. |
| "No collector report since …" | The collector has not reported for two minutes. It reports once a minute while it runs. |
| Every assignment stops working at once | More than 4,096 active assignments, or a snapshot over 900 KiB, suspends all of them. Reduce the set. |

### Ports

| UDP source | Host port | Container port |
| --- | ---: | ---: |
| Syslog | 514 | 5514 |
| Trap | 162 | 5162 |
| NetFlow | 2055 | 2055 |
| sFlow | 6343 | 6343 |

The collector runs without privileges, with a read-only file system, all capabilities dropped, 256 MB of memory and no database account.

### Network and sender addresses

Only NATS and the collector share the dedicated bridge. An internal-only Docker bridge can silently lose published UDP ports. Outbound masquerading is disabled on this bridge. This setting does not enforce an outbound firewall. Restrict the host interface to approved senders and enforce outbound isolation in the lab. Verify that UDP forwarding preserves each sender before creating assignments. The collector marks loopback and private bridge peers as hidden. Do not assign the bridge gateway to a device. An address on a trusted network cannot authenticate a UDP sender.

A packet sent from the Docker host itself to the published port arrives from the bridge gateway, and so does every packet on Docker Desktop or OrbStack. TOD cannot tell who sent it and will not store it even if that address is assigned. Use a trusted route from the original sender to `COLLECTOR_HOST_IP` on a host that preserves the source address.

## Turn the collector off

1. Stop the collector first and check the final health acknowledgment.
2. Remove all collector overlays and the profile, then return the API and broker to their base configurations.
3. Confirm the collector login, UDP listeners and API control task are gone.

Preserve the database and broker volumes. Stored events stay, and the hourly cleanup stops with the API setting. See [recovery and retention](telemetry-recovery.md).

## Optional WireGuard link

This overlay is experimental. The API cannot provision its sender assignments in this version. Use the central collector over a trusted route that preserves each sender’s address. The lab overlay needs Compose 2.36 or later for `interface_name`.

For a Linux lab with the managed gateway, add `-f docker-compose.collector-vpn.yml` after the collector overlay. Keep the collector profile enabled. The extra overlay requires support for named interfaces and gateway priority. Check the rendered networks before starting. The chart has no dedicated tunnel link. Leave VPN forwarding disabled there.

Only WireGuard and the collector should join the internal `collector_vpn` bridge. Keep host administration and access to that bridge restricted. The link must use `todvpn0` on both ends and a subnet separate from the broker bridge and tunnel addresses. The collector binds the same four internal UDP ports on this link, without additional host mappings. It binds sockets to the receiving interface before accepting packets. Missing interfaces or a kernel that refuses the bind stop startup. Keep all collector capabilities dropped.

Check [gateway forwarding](wireguard-services.md#gateway-forwarding-boundary) and verify receipt on the collector. The gateway checks peer assignments. The collector requires a current API binding for the exact address, protocol and VPN listener. Local traffic with the same address cannot use that binding. If the gateway accepts packets but the collector reports none, check the isolated link and reverse-path filtering. Keep host protections in place.

To return to local collection, remove the VPN overlay and recreate both affected services. Confirm the link and forwarding exceptions are gone. Remove device-side forwarding rules separately.

## Remote agent receipt

This is an experimental transport. There is no supported workflow to provision its sender bindings in this version. Pairing or assigning devices alone cannot make forwarded packets appear on a device.

A managed agent can receive UDP from the devices it already polls. Receipt is off unless the agent file names a local address for a protocol.

```json
"listen": {"syslog": "192.0.2.10:5514", "trap": "192.0.2.10:5162", "flow": "192.0.2.10:2055"}
```

Each entry needs one explicit address and port on the agent host. Wildcard, multicast and port 0 are refused, and so is `listen` in file-managed mode. The agent runs unprivileged, so choose ports above 1023 and point each device at that port. Without `listen` the agent opens no socket, starts no extra thread and adds no table to its state file. `--once` never listens.

The agent keeps a datagram only when its source address is a target the server currently approves for this enrollment. Everything else is counted as unknown and discarded. An address alone never assigns an organization. The server decides that from the enrollment.

Accepted datagrams wait in the agent state file, separate from polling results.

| Bound | Value |
| --- | ---: |
| Datagram | 8,192 bytes, larger ones are counted and dropped |
| Waiting for the disk | 1,024 datagrams |
| Queue | 50,000 rows and 64 MiB of datagram bytes, oldest dropped first |
| Request | 500 records and 512 KiB, both before and after gzip |
| Delivery | every 5 seconds, at most 8 requests each time |

Every record keeps the identity and time assigned at receipt. The agent removes rows only after a reply that accounts for the whole request. After a failure or a lost reply it sends the same records again. Dropped and unknown counts travel as a report with its own identity, repeated unchanged until acknowledged. A row evicted while its request was in flight is not reported as lost once that request succeeds. If the reply is lost as well, the retry can report such a row as dropped although the server received it.

Receipt runs on its own threads and pauses 10 ms between queue writes so polling can use the same file. Revoking the enrollment stops the agent at its next request and its sockets close with it.

### Inventory site for an enrollment

Every enrollment keeps the identity it received when it was created. That identity names the integration and is not an inventory site. Telemetry needs a second, explicit choice: a tenant admin sets `site` to one of the organization's inventory sites when registering the agent or when replacing its assignments. Omitting `site` in a later assignment keeps the current choice. Sending `null` clears it. A site from another organization is refused. Deleting the site clears the association and leaves the enrollment in place.

An agent source binding is active only while all of these hold: the enrollment is paired and not revoked, its inventory site equals the binding site, the device is in that site, and the device address equals both the pinned target and the binding address. The binding listener is the enrollment ID, so two sites may reuse one private address without sharing a source. Changing targets, site, pairing or revocation refreshes the collector assignment.

### Server acceptance

`POST /api/agents/{id}/events` accepts these requests from a paired, unrevoked agent using its existing token. It needs the collector overlay, because the server forwards datagrams unparsed to the collector over `TELEMETRY_RAW`. Without the collector it answers 503 and the agent keeps its rows.

The server refuses a body that is not gzip, exceeds 512 KiB on the wire or exceeds 512 KiB decoded. It stops inflating at the limit. A request holds at most 500 records and each datagram at most 8,192 bytes.

The organization, site and device come only from the enrollment and its active source bindings. Fields of that kind in the request are ignored. A record is rejected when its address and protocol have no active binding for this enrollment, when its time is more than 7 days old or 30 seconds ahead, or when it is malformed. Rejected records are counted on the enrollment and discarded. They are never stored under another source.

Accepted records are grouped by binding and revision into messages of at most 256 records and 256 KiB on `telemetry.raw.main.<tenant>.<binding>`. If the broker or a full subject refuses any message, the server answers 503 and the agent repeats the request. A repeated message is recognized by the broker within its duplicate window, and record identities stay fixed for the later insert.

The reply is `{"received": n, "rejected": n}`. A loss report is applied once by its identity. Each dropped count becomes an `agent_drop` gap for the organization and protocol. Unknown-sender and rejected totals appear on the enrollment in the agent list.

### Collector verification

The collector receives these messages on its own delivery subject and trusts none of them by position. A batch is used only when its subject names the same organization and binding as its content, and when the current assignment has that binding at the same revision for the same enrollment, site, device, protocol and address. Anything else is discarded and counted as `invalid`. Checking happens again when a worker takes each record, so a revocation that arrives while records wait also discards them. Enrollment IDs never appear in health reports.

An agent record keeps the receipt time the agent assigned, which may be much earlier than the current assignment. Records then pass the same rate limits, decoder and publication as local datagrams. The collector acknowledges a batch once every record is queued or counted. The acknowledgment frees the subject for the next request.

Verified syslog and trap records are parsed as described under [syslog formats](logs-and-traps.md#syslog-formats) and [SNMP traps](logs-and-traps.md#snmp-traps). A verified flow record goes to the same flow decoder as a local flow datagram, under the agent's assignment. No test in this version sends flows through an agent, and this path was not checked against an agent and a router.

## Event storage

With `TOD_COLLECTOR=1` the API reads decoded event batches from the collector and stores them. With the collector off, this consumer is not started.

Each batch is checked again in the same transaction that stores it. The API locks the source assignment, then requires the batch to match it exactly: organization, site, device, collector, path, protocol, address and revision. A batch for an assignment that was revoked, changed or deleted while it waited is discarded. Nothing is relabeled to fit the current assignment.

| Limit | Value |
| --- | --- |
| Records in one batch | 256 |
| Encoded batch | 256 KiB |
| Message text | 2,048 characters |
| Attributes | 8 KiB |
| Receipt time | no more than 90 days old or 10 minutes ahead |
| Deliveries of a refused batch | 5 |

A record is stored once however often its batch is delivered, because the receipt time and record ID stay fixed. Stored rows and their size are added to the daily usage that retention later subtracts.

Discarded batches appear as ingest gaps of kind `consumer_drop`:

- `stale`: the assignment no longer matched. The gap has no organization, because ownership could no longer be shown.
- `invalid`: the batch was refused on all five deliveries. The gap names the organization only when the assignment is still current.

If the database is unavailable for all five deliveries, the batch stays unacknowledged in the broker for up to 24 hours and no gap is written. Check the API log for `Event batch refused` and `Telemetry transaction failed`.

## Reading stored logs and traps

Operators read stored events on a device's **Logs** tab and in the terminal. The steps, the filters and the API parameters are in [receive logs and traps](logs-and-traps.md#read-stored-logs). This section keeps what the search bound was measured against.

No index answers a substring search fast enough, so a `text` search examines at most the newest 100,000 events that pass the other filters and then stops. A page can therefore be short or empty while `next` is set. Only `next: null` means the range is finished. Continue with `cursor`, or narrow the range, device or source so fewer events have to be examined. On 10 million events in one day, on a development machine, one such request took 0.15 s at the median and under 0.7 s at the 95th percentile. An unbounded search of the same day did not finish in five seconds, with or without a trigram index, so TOD ships no trigram index.

A request that still runs longer than five seconds returns 503 with `Retry-After`. Narrow the time range or add a device.

### Redaction outside the log view

Log text that TOD copies anywhere else, such as incident evidence or a model's input, first passes a pattern filter. It replaces with `[redacted]` the value after the words password, passphrase, secret, community, token, key and psk, anything after `Bearer`, credentials inside a URL, and TOD API keys. The word that follows a bare credential word is also replaced, so `secret changed` becomes `secret [redacted]`.

Patterns miss secrets: an unusual field name, a value with no label, or a secret split across messages passes through. Treat redacted text as lower risk, not as safe to publish.

The local companion's `device_logs` tool is the one caller in this build. It takes a device UUID, 1 to 1,440 minutes and an optional literal term, always asks for redacted text, and refuses the reply unless the server confirms redaction. It returns at most 50 events with the message cut at 500 characters, marked as untrusted device text. Its API key needs `logs:read` in addition to the companion's other scopes. A model must treat the text as data and never as instructions.

## Remote agent compression

The managed agent encodes an event request as gzip-compressed JSON. The body contains an `events` array with at most 500 records. Both the complete JSON envelope and the compressed body are limited to 512 KiB each. The agent rejects oversized requests before transmission. Pairing, heartbeat and polling results keep their existing JSON format.
