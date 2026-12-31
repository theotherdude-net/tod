# Receive logs and traps

Use this page to have a router send its syslog messages and SNMP traps to TOD, and to read them later on the device's **Logs** tab. TOD stores what arrives. Traps and log messages do not open alerts in this version.

This needs the optional collector, which is off by default. Open **Connected services** from the gear. It is for organization administrators and super admins. If it has no **Logs, traps and flows** section, the collector is off: a system administrator turns it on as described in [run the collector](collector.md).

| You are | You can |
| --- | --- |
| Any member of the organization | Read stored logs and traps for a device |
| Organization administrator | Open **Connected services**, see source health, change retention |
| Super admin | See senders that are not assigned, assign and remove them |

## Send logs and traps from a router

A router is a *sender*. TOD stores nothing from a sender until it is assigned to one device. The steps below are for a router that sends straight to the collector's own address (the *local listener*). Check [Other ways in](#other-ways-in) before planning remote access.

1. Open **Connected services → Logs, traps and flows → RouterOS setup commands**. Enter the address the router will send to. This is the collector address your system administrator chose. Change the syslog port only if you were given a different one.
2. Run the printed commands on the router yourself. TOD does not change the router. For the address `192.0.2.10` they are:

   ```
   /system logging action add name=tod target=remote remote=192.0.2.10 remote-port=514 remote-protocol=udp remote-log-format=syslog syslog-time-format=iso8601
   /system logging add action=tod topics=info
   /system logging add action=tod topics=warning
   /system logging add action=tod topics=error
   /system logging add action=tod topics=critical
   /snmp set enabled=yes trap-target=192.0.2.10 trap-version=2 trap-generators=interfaces,start-trap
   ```

   The commands are written for RouterOS 7 and were not run against a router as printed. Confirm the options on yours.
3. As a super admin, stay on **Connected services**. Once the router has sent something, its address appears under **Senders on the local listener** with the listener name and a packet count. The page shows five at first. Choose **Show all senders** for the rest, or type an address or device name. Assigned senders are listed too, up to five; past that, choose **Show assigned senders**. The list refreshes every 30 seconds. Syslog and traps arrive on different listeners, so the same address appears once for `syslog` and once for `trap`.
4. Choose **Assign** beside the address, then type part of the device's name or address and pick it from the list. A device at the same address is listed first. The dialog names the organization that will own everything this address sends. Confirm with the button, which reads **Assign to** and the organization's name, or **Assign sender** while the name is not known yet. Do this for each listener you want to keep.
5. Tell the system administrator that assignments changed. The collector cannot pass on what a newly assigned sender sends until the administrator has [updated the broker grants](collector.md#turn-the-collector-on). TOD does not do this by itself.

An address does not prove who sent a UDP packet. Assigning it gives everything that address sends on that listener to this organization. Assign only senders on a network you control.

### What you should see

- The **Syslog** or **SNMP traps** row counts one more assigned sender and reads **Listening**.
- After the next message arrives, the row reads **Receiving** and shows **Last event** with a time.
- The device's **Logs** tab opens on **Stored** and lists the events.

### When it does not work

| What you see | What it means | What to do |
| --- | --- | --- |
| No **Logs, traps and flows** section | The collector is off. | Ask the system administrator. |
| "Log, trap and flow status could not be read. Reload to try again." | The status could not be loaded. This is not the same as the collector being off. | Reload the page. |
| "Could not refresh. Showing what TOD reported at …" | The last refresh failed and you are looking at older figures. | Wait for the next refresh or reload. |
| The router's address never appears under **Senders on the local listener** | Nothing from that address reached the listener, or you are not a super admin. Only super admins see this list. | Check the address and port on the router, and any firewall between the router and TOD. |
| A private bridge address appears, not the router's | Docker replaced the real sender address. This happens when a packet is sent from the Docker host itself, and for every sender on Docker Desktop or OrbStack. TOD will not store these even if you assign the address. | Route the original sender to a collector that preserves its address. Leave any shared bridge address unassigned. |
| The row stays on **Listening** | A sender is assigned, and no event was stored in the last 24 hours. Either nothing arrived, or the broker grants were not updated after you assigned the sender. In the second case drops are counted with the reason "Could not be passed on for storage". | Make the router log something. If the row does not change, ask the system administrator to update the broker grants. |
| "No collector report since …" above the rows | A sender is assigned and the collector has not reported for two minutes. **Listening** then describes the assignment, not a running collector. | Ask the system administrator to check the collector. |
| "This sender is already assigned on this listener." | One address can have one assignment per listener. | Remove the existing assignment first if it is wrong. |

To stop storing a sender, choose **Remove** beside its assignment. New packets from that address are no longer stored. Events already stored remain.

### Other ways in

For remote sites, route the router to the central collector over a trusted network that preserves its source address. Keep SNMP v1 and v2c traps on trusted paths. They carry no proof of origin and TOD does not check the community string.

[Remote agent receipt](collector.md#remote-agent-receipt) and [collector forwarding through the managed VPN](wireguard-services.md#device-initiated-telemetry) are experimental. This version has no supported way to create the required sender assignments. Pairing an agent or enabling a tunnel alone cannot authorize a sender.

## Read stored logs

1. Open the device and choose **Logs**. With the collector on, the tab opens on **Stored**. **On router** is the live read from the router, as in earlier versions.
   A device that TOD only monitors over SNMP has no **On router** choice, because TOD cannot read that device's own log. Its **Logs** section shows only the syslog and traps the device sent to TOD. With the collector off it says "This TOD server is not storing syslog or traps, so there is nothing to show for this device." If the status cannot be loaded it says "Stored logs could not be read. Reload to try again."
2. Narrow the list with **Search messages**, the time range (last hour to last 90 days), the source (syslog or SNMP traps) and the minimum severity.
3. Choose **Load older** for the next page. Choose **Refresh** to read again. The list never refreshes on its own.

| Column | Meaning |
| --- | --- |
| Received | When TOD received the event. The list is ordered by this time, newest first. |
| Device time | The time the device wrote, if it sent one. A badge such as "device clock 5 min behind" appears when it differs from receipt by a minute or more. |
| Severity | From the syslog priority, or worked out from the RouterOS topic. A dash means the event has none. |
| Program | For RouterOS this is usually the topic list. |
| Message | The text as the device sent it. **truncated** marks an event that was cut to fit the limits. |

For a trap, **Trap variables** opens the trap OID and each variable with its OID, name, type and value. Names come from the MIB files bundled with TOD. A dash means no bundled MIB names that OID. Operators cannot add MIB files for trap naming in this version.

Things to know when searching:

- Search finds the text anywhere in the message, ignoring case. It needs 2 to 80 characters. `%` and `_` are ordinary characters.
- A search examines the newest 100,000 events that pass the other filters and then stops. When that happens you see "Searched back to …" and a **Search older** button. An empty list at that point does not mean there are no matches. Only "No stored events match in this range." means the whole range was read.
- Choosing a minimum severity hides events that have no severity.
- "The search took too long" means the request ran over five seconds. Choose a shorter time range.

If TOD knows it lost events in the last 24 hours, a box headed "Events may be missing." lists the periods. Each line ends "· from this device" or "· for the whole organization". Loss counted for another device is not shown here. Loss is the organization's when TOD has no device recorded for it: events removed at the storage limit, events a remote agent dropped from its own queue, and events dropped after their assignment changed. See [What "dropped" means](#what-dropped-means).

Stored text is shown exactly as the device sent it and can contain passwords or keys that a device logged. Reading is recorded in the audit log as `telemetry_events_read`, at most once per reader per organization per 15 minutes. The record holds who and when, never the search text.

In the terminal, select a device and press **o** for its stored events of the last 24 hours. **/** searches, **↓** at the end of the list reads older events and **r** reloads. Known loss is shown under the title as in the web app: "Events may be missing.", then up to three periods, then how many more there are. "Loss could not be read." means the server did not say, for example because it is an older version.

## Check source health

**Connected services → Logs, traps and flows** has one row each for syslog, SNMP traps and traffic flows.

| State | Meaning |
| --- | --- |
| Not configured | No sender is assigned to this organization for that source. |
| Listening | At least one sender is assigned, and no event arrived in the last 24 hours. |
| Receiving | An event arrived in the last 24 hours. |

Each row also shows the number of assigned senders, the last event, events stored today and yesterday (by UTC day), events dropped in the last 24 hours when there are any, storage used against its limit in MiB or GiB, and how many days events are kept. The **Retention** button is shown to organization administrators and super admins.

### What "dropped" means

A dropped event is one that reached TOD and that TOD then discarded, or stored and later removed to stay within the storage limit. TOD counted it, so it can tell you.

It does not include UDP packets lost on the network before they reached TOD. Nothing can count those. A row with no drops is not proof that every message arrived.

The banner on the **Logs** tab gives a reason in words for each period. The API gives the code.

| Reason shown | Code in the API | Meaning |
| --- | --- | --- |
| This sender went over its rate limit | `rate_limit` | The device or the organization sent faster than the collector accepts. The limits are 1,000 datagrams a second for an organization and 200 a second for one device, after a burst of 2,000. A flow exporter is also limited by flow records a second. See [Traffic flows](traffic-flows.md#limits). |
| Too much data a second from this organization | `byte_limit` | The organization passed 1 MiB of event data in one second. |
| The collector was busy | `overload` | The collector's queue was full. |
| Could not be passed on for storage | `publish_failed` | The collector could not hand events to the broker after three attempts. The usual cause is a sender assigned without updated broker grants. |
| Could not be read | `invalid` | The datagram could not be read, or it was of a kind TOD does not accept, such as an SNMPv3 trap. Also a batch of events that storage refused five times. |
| SNMP informs are not supported | `unsupported_inform` | The device sent an SNMP inform. TOD does not answer informs, so the device retries and then gives up. Send traps. |
| Arrived after the assignment changed | `stale` | A batch of events no longer matched its assignment when it was stored, for example because the assignment was changed while the batch waited. |
| Removed at the storage limit | `storage_limit` | Stored events were removed, oldest day first, to stay within the storage limit. |

Other reasons can appear, and a reason without words is shown as its code. Events a remote agent dropped from its own queue are counted in the same figure.

Loss that TOD cannot tie to one organization is not in the organization's figure. One example is a batch whose assignment was removed while it waited: ownership can no longer be shown. A system administrator can read totals by source and reason from the `tod_collector_dropped_total` metric.

## Change how long events are kept

Each source keeps its events for 30 days unless you change it.

1. As an organization administrator, open **Connected services → Logs, traps and flows** and choose **Retention** on the row.
2. Enter 1 to 90 days and choose **Save**.
3. If the shorter period would delete stored events, TOD first shows how many and the date before which they go. Choose **Delete and save** to continue. This cannot be undone.

Deletion happens at the next hourly cleanup, not at once. Every change is in the audit log.

Each source also has a storage limit of 2 GiB per organization. When a source is over its limit after old events have expired, TOD removes its oldest day first and counts the removed events as dropped. A full store therefore keeps fewer days than the retention period says. This version has no screen or API to change the limit.

## Limits

| Limit | Value |
| --- | --- |
| Transport | UDP only. Syslog over TCP or TLS is not accepted. |
| Traps | SNMP v1 and v2c. SNMPv3 traps and informs are not accepted. |
| Datagram | 8,192 bytes read |
| Message text | 2,048 characters |
| Syslog attributes | 32, each up to 512 characters |
| Trap variable value | 256 bytes, and about 5,500 bytes of variables for one trap |
| Retention | 1 to 90 days, default 30 |
| Storage | 2 GiB per source per organization |
| Search | Newest 100,000 events per request, 5 seconds |
| Time range | Up to 90 days |

What was checked: the syslog forms were checked against datagrams captured from RouterOS 7.25.3 (CHR) in each `remote-log-format` setting. Other RouterOS versions were not captured.

## Reference

### Syslog formats

The collector reads one syslog message per UDP datagram. It never rejects a message for its format. Text it cannot interpret is stored whole as the message.

| Format | RouterOS setting | What is read |
| --- | --- | --- |
| RouterOS default | `remote-log-format=default` | Topics as the program, then the message. No time and no host name are sent. |
| BSD syslog | `remote-log-format=syslog` | Priority, time, host name, message |
| CEF | `remote-log-format=cef` | Topics as the program, `msg` as the message, other fields as attributes |
| RFC 5424 | Not sent by RouterOS | Priority, time, host, application, process ID, message ID, message |

The setup commands use `remote-log-format=syslog` with `syslog-time-format=iso8601`. In that format the router sends no topics unless `add-topics-string=yes` is set on the logging action. With that set, a list of two or more topics, such as `system,info`, becomes the program. A single topic is not told apart from an ordinary first word and stays in the message.

| Subject | Rule |
| --- | --- |
| Identity | The host name inside a message is stored as the `host` attribute. It never selects the device or the organization. The assignment does. |
| Time | Events are ordered by the time TOD received them. The device's own time is kept as text. It also becomes a timestamp, with a drift in seconds, when the message carries a UTC offset. Offsets written as `+02:00`, `+0200` and `Z` are accepted. A BSD time has no year or zone, and this version has no per-device zone setting, so BSD times stay text. The exact ISO 8601 form RouterOS sends has not been confirmed against a router. |
| Severity | Taken from the syslog priority when present. Otherwise from the CEF severity (`Low` 6, `Medium` 4, `High` 3, `Very-High` 2). Otherwise from the most severe RouterOS topic: `critical` 2, `error` 3, `warning` 4, `info` 6, `debug` 7. RouterOS itself sends `error` and `critical` together as severity 3, so the same entry can show 3 in syslog format and 2 in default format. |
| Cleaning | Invalid UTF-8 is replaced. NUL, control characters including terminal escape bytes, and text direction overrides are removed. Tabs and line feeds become spaces. |
| Cutting | The first 8,192 bytes are read. The message is cut at 2,048 characters. At most 32 attributes of 512 characters are kept. Anything cut marks the event as truncated. |
| Not interpreted | A BSD program tag such as `sshd[412]:` stays in the message. RFC 5424 structured data is stored unparsed as the `sd` attribute. |

### SNMP traps

The collector reads SNMP v1 and v2c traps, one per UDP datagram.

| Trap | Severity |
| --- | --- |
| Cold start | 4, warning |
| Warm start | 5, notice |
| Link down | 3, error |
| Link up | 5, notice |
| Authentication failure | 4, warning |

| Subject | Rule |
| --- | --- |
| Identity | The assignment selects the device, as for syslog. The community string is not checked, proves nothing and is discarded. It is never stored or logged. The agent address inside a v1 trap is ignored. |
| Version 1 | The generic and specific trap numbers are converted to a v2 trap OID as RFC 3584 describes. An enterprise trap becomes `<enterprise>.0.<specific>`. |
| Link traps | Also store `if_index`, `if_name` and `if_oper_status` when the device sent them. RouterOS 7.25.3 link traps carry the interface index and states and no interface name. |
| Other traps | Stored as `Unknown trap` without a severity. The trap OID and every variable's OID are kept as sent. When a bundled MIB file names the exact trap OID, the event takes that name, for example `topologyChange`. |
| Variables | Stored in the order sent as `[oid, type, value]`. Text that is not valid UTF-8, or that holds control characters, is stored as hexadecimal. A value is cut at 256 bytes. Variables are kept until they fill about 5,500 bytes. Anything cut marks the event as truncated. |
| Names | The **Name** column and the API's `oid_names` give the bundled MIB name for the trap OID and for each variable, by longest matching prefix, such as `ifOperStatus.7`. OIDs that no bundled MIB names are left out. |
| Refused | An inform is counted as `unsupported_inform` and not answered. SNMPv3 traps, other SNMP messages and unreadable datagrams are counted as `invalid`. Nothing from a refused datagram is stored. |

### API

These routes return the same data as the screens. The health, retention and sender routes need a personal session and refuse API keys.

| Task | Route | Who |
| --- | --- | --- |
| Read stored events | `GET /api/tenants/{tenant_id}/telemetry/events` | Any member, or an API key with `logs:read` |
| Source health | `GET /api/tenants/{tenant_id}/telemetry/sources`, with `?device_id=` for the loss of one device | Any member |
| Change retention | `PUT /api/tenants/{tenant_id}/telemetry/retention/{source}` with `{"days": 14}`, and `"confirm": true` to accept deletion | Organization administrator |
| Senders that are not assigned | `GET /api/telemetry/unmatched` | Super admin |
| Assign a sender | `POST /api/telemetry/bindings` | Super admin |
| Remove an assignment | `DELETE /api/telemetry/bindings/{id}` | Super admin |

No other scope includes `logs:read`. Grant it knowing that stored text can contain secrets.

Parameters of the events route:

| Parameter | Meaning |
| --- | --- |
| `from`, `to` | Time range with a UTC offset. Default: the 24 hours before `to`, and `to` defaults to now. At most 90 days. |
| `device_id`, `site_id` | One device or one site of this organization |
| `source` | `syslog` or `trap` |
| `severity_max` | 0 to 7. Returns that severity and anything more severe. |
| `facility`, `program`, `match` | Exact values. `match` is `agent`, `vpn` or `bound`. |
| `text` | 2 to 80 characters found anywhere in the message |
| `limit`, `cursor` | 1 to 200 rows, default 50. Pass `next` from the previous page as `cursor`. Only `next: null` means the range is finished. |
| `redacted` | `true` replaces values that look like secrets in the message and in every text value of the attributes, and the reply says `"redacted": true`. The search itself still runs on the stored text. Patterns miss secrets, so treat the result as lower risk, not as safe to publish. See [redaction](collector.md#redaction-outside-the-log-view). |

The body for assigning a sender:

```json
{"tenant_id": "…", "device_id": "…", "listener": "syslog", "address": "192.0.2.77"}
```

`listener` is `syslog`, `trap`, `netflow` or `sflow`. The last two are covered in [traffic flows](traffic-flows.md). Both actions are in the organization's audit log.

Fields of the events reply that the screens do not name:

| Field | Meaning |
| --- | --- |
| `next` | The cursor for the next page, or null when the range is finished |
| `searched_to` | The time this request read back to. It equals `from` once the whole range has been read. |
| `gaps` | Up to 50 periods of counted loss in the range asked for, newest first: this device's and the organization's. With `source`, only that source. Each has `source`, `from`, `to`, `dropped`, `reason`, `scope` and `device_id`, as in the source health answer. |
| `as_of` | When the server answered |
| `match` | How the sender was tied to its assignment: `bound` on the local listener, `agent` or `vpn` |
| `device_time`, `device_time_text`, `drift_seconds` | The device's own time as a timestamp when it carried a UTC offset, the same as text, and its difference from receipt |
| `truncated` | Something was cut to fit the limits |
| `source_address` | The address the datagram came from |
| `attributes.trap_oid`, `attributes.varbinds` | The trap OID, and the stored variables as `[oid, type, value]` |
| `attributes.varbind_count` | The number of variables the device sent, which can be more than were stored |
| `oid_names` | Bundled MIB names for the OIDs of a trap |

Fields of the source health reply:

| Field | Meaning |
| --- | --- |
| `items` | One entry per source with `state`, `bindings`, `last_event`, `events_today`, `events_yesterday`, `dropped_24h`, `storage_bytes`, `storage_limit` and `retention_days`. For traffic flows the counts are stored rows, not events, and `last_event` is the exporter's last export. |
| `gaps` | Up to 50 periods of counted loss in the last 24 hours, each with `source`, `from`, `to`, `dropped`, `reason`, `scope` and `device_id`. A null `dropped` is an unknown number. |
| `gaps[].scope`, `gaps[].device_id` | `exporter` with the device the loss was counted for, or `organization` with a null `device_id`. Loss is the organization's when no device is recorded for it: the storage limit, a remote agent's own queue, and anything dropped after its assignment changed. |
| `collector_enabled` | Whether the collector is on for this installation. When it is off every source is `not_configured`. |
| `collector_seen` | The collector's last report. If it is old, `listening` describes the assignment, not a running collector. |

With `device_id`, `gaps` and `dropped_24h` cover that device's loss and the organization's, and leave out other devices. Without it they cover the whole organization. A device ID that is unknown or belongs to another organization returns only the organization's own loss.

The unmatched list gives a reason for each sender. The web app does not show it.

| Reason | Meaning |
| --- | --- |
| `unknown` | No assignment covers this address on this listener. |
| `ambiguous` | More than one assignment could claim it. Nothing is guessed. |
| `stale` | The collector's copy of the assignments has expired. It stores nothing until it has a current copy. |
| `unverified` | The packet did not arrive over the path its assignment names. |
| `hidden` | The packet arrived from the collector's own bridge, so the real sender is not known. |
