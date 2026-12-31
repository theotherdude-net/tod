# Traffic flows

Interface charts tell you how much traffic crossed a port. Flows tell you who it was: which addresses, which conversations and which services. Use this page to have a router export flows to TOD and to read the result under **Traffic → Flows**.

This needs the optional collector, which is off by default. If **Traffic** has no **Interfaces / Flows** switch, the collector is off: a system administrator turns it on as described in [run the collector](collector.md).

TOD accepts NetFlow version 5, NetFlow version 9 and IPFIX on UDP 2055, and sFlow version 5 on UDP 6343.

| You are | You can |
| --- | --- |
| Any member of the organization | Read flows |
| Organization administrator | See flow health and change retention under **Connected services** |
| Super admin | Assign and remove flow senders |

## Export flows from a router

A router that exports flows is an *exporter*. TOD decodes nothing from an exporter until its address is assigned to one device.

1. Open **Connected services → Logs, traps and flows → RouterOS setup commands** and enter the address the router will send to. This is the collector address your system administrator chose.
2. Run the flow commands on the router yourself. TOD does not change the router. For the address `192.0.2.10` they are:

   ```
   /ip traffic-flow set enabled=yes interfaces=all active-flow-timeout=1m inactive-flow-timeout=15s
   /ip traffic-flow target add dst-address=192.0.2.10 port=2055 version=ipfix v9-template-refresh=20 v9-template-timeout=1m
   ```

   `active-flow-timeout=1m` makes a long flow report every minute. The RouterOS default is every 30 minutes, which delays totals. The commands are written for RouterOS 7 and were not run against a router as printed. Confirm the options on yours.
3. As a super admin, stay on **Connected services**. Once the router has exported something, its address appears under **Senders on the local listener** with the listener `netflow`. The list refreshes every 30 seconds.
4. Choose **Assign** beside the address and select the device. The dialog names the organization that will own everything this address sends. Confirm with the button, which reads **Assign to** and the organization's name.
5. Tell the system administrator that assignments changed. The collector cannot pass on what a newly assigned exporter sends until the administrator has [updated the broker grants](collector.md#turn-the-collector-on). TOD does not do this by itself.

An address does not prove who sent a UDP packet. Assign only senders on a network you control.

### What you should see

- The **Traffic flows** row on **Connected services** counts one more assigned sender and reads **Listening**, then **Receiving** with a **Last export** time.
- A few minutes later, **Traffic → Flows** lists the device. A minute of traffic is stored about two minutes after it ends.

### When it does not work

| What you see | What it means | What to do |
| --- | --- | --- |
| "No device has sent flows in this window." | No assigned exporter has stored flows in the chosen time range. | Check that the sender is assigned and that the **Traffic flows** row reads **Receiving**. Wait a few minutes after the first export. If the row stays on **Listening**, ask the system administrator to update the broker grants. |
| The address never appears under **Senders on the local listener** | Nothing from that address reached UDP 2055, or you are not a super admin. | Check the target address and port on the router, and any firewall between them. |
| "This device sent no flows in this window. That is different from zero traffic." | The exporter was silent for the whole range. TOD cannot tell an idle link from a stopped export. | Check the export on the router. |
| "… data sets arrived before their template." | Version 9 and IPFIX describe their records in a template that the router repeats. Data that arrives before the first template cannot be read. | Expected just after assigning, until the router sends its template again. |
| Far less traffic than the interface chart shows | [FastTrack](https://manual.mikrotik.com/docs/firewall-and-quality-of-service/packet-flow-in-routeros/) bypasses Traffic Flow for accelerated packets. Other packets in the same connection can still appear. MikroTik documents that traffic forwarded in hardware is not exported. Export packets lost on the way and a sampling rate the router did not state are other possible reasons. | See [Compare with the interface counter](#compare-with-the-interface-counter). |

For a remote site use a trusted route to the central collector that preserves the sender address. Review the [limits of the experimental transports](logs-and-traps.md#other-ways-in).

## Read the Flows view

Open **Traffic** and choose **Flows**.

1. Choose the exporter. The list holds the devices that exported in the chosen range, largest first, with the total for each. Each entry says which measure it shows: "estimated" when TOD has an estimate for all of that exporter's rows, otherwise "as sent". Do not compare an estimated figure with one as sent. TOD shows one exporter at a time and never adds them together, because two routers on one path report the same traffic. With 100 or more exporters you see "The 100 largest exporters are listed. There may be more."
2. Choose the time range: last hour, 6 hours, 24 hours or 7 days.
3. Choose how to group the traffic.

| Tab | One row is | Use it to |
| --- | --- | --- |
| Sources | One source address | Find who sent the most |
| Destinations | One destination address | Find what was reached the most |
| Conversations | Source, destination, protocol and service port | See who talked to whom. At most 24 hours. |
| Applications | Service name, protocol and port | See what kind of traffic it was |

The table lists the 25 largest groups. When the list is full it says "The 25 largest. There may be more." There is no next page: choose a shorter range to see more detail. **Bytes** is what the exporter sent, in KiB, MiB and GiB, which are powers of 1,024. **Share** is the group's part of all bytes from that exporter in the range, including traffic that is not listed. A share under half a percent reads "<1%". Below the table, "Flows stored from … to …." gives the first and last minute that have data. The view reads again every minute. If reading fails you see the reason and a **Retry** button.

Two marks can appear on a row:

- **(by port)** after an application name means the name was taken from the port number. It is a guess: anything can use port 443.
- **time estimated** means the exporter's clock could not be used, so TOD placed the flow by the time it arrived. The lines above the table then include "Some flows did not say when they happened; TOD used the time they arrived."

### The coverage lines

The lines above the table say how complete the answer is. Read them before you trust a total.

| Line | Meaning |
| --- | --- |
| "The exporter reports no sampling." | Every packet was counted. RouterOS says this in NetFlow version 9. |
| "Sampling rate unknown. Bytes are as sent." | The exporter did not say whether it samples. RouterOS version 5 and unsampled IPFIX are in this group. |
| "The Estimated column is scaled up from 1 in 100 sampling." | The exporter counts one packet in 100. An **Estimated** column appears. See [Sampling](#sampling). |
| "Lost in this window: … flow records, … export packets." | Exports that never reached TOD. The router numbers what it sends, so TOD can count the holes. The totals are too low by an unknown amount. |
| "… data sets arrived before their template." | Data TOD could not read yet. See the table above. |
| "… in smaller conversations is not listed." or "… as sent (… estimated) in smaller conversations is not listed." | TOD keeps addresses for the 1,000 largest rows of each minute. The rest is added into one row without addresses. It is in the total and in **Share**, and it cannot be listed. |
| "Flows account for 97% of the interface counter in this window." or "Not compared with the interface counter: …" | Shown when you opened the flows of one interface. See [Compare with the interface counter](#compare-with-the-interface-counter). |
| "Traffic forwarded in hardware may be missing." | Always shown, whatever the router. MikroTik documents that traffic forwarded in hardware is not exported. TOD's developers could not check this, having only a virtual router. |

A separate box, "TOD discarded flow detail in this window.", lists loss that TOD itself counted, with a reason. Each line ends "· from this exporter" or "· for the whole organization". Loss counted for another exporter is not shown.

| Reason shown | Code in the API | Meaning |
| --- | --- | --- |
| Detail dropped: this exporter reached its share of conversations | `key_share` | One exporter had more than 20,000 conversations in memory at once. New ones were added to the row without addresses. Bytes are kept, detail is lost. |
| Detail dropped: the collector's conversation table was full | `key_table` | The collector held 200,000 conversations across all exporters. The same happens. |
| This sender went over its rate limit | `rate_limit` | The exporter sent more export packets or more flow records a second than the collector accepts, or the organization sent more packets a second than it accepts. The refused packets are missing from the totals. See [Limits](#limits). |
| Could not be read | `invalid` | An export packet could not be read. |
| Removed at the storage limit | `storage_limit` | Stored flows were removed, oldest day first, to stay within the organization's storage limit. |

Other reasons can appear. A reason without words is shown as its code. See [What "dropped" means](logs-and-traps.md#what-dropped-means).

### Sampling

A router that samples counts one packet in N and exports only those.

- **Bytes** is always what the exporter sent. TOD never multiplies it.
- When the exporter states its rate, each row also has an estimate: the bytes times the rate. This is the **Estimated** column.
- A total has an estimate only when every row in it has one. Otherwise the column shows a dash.
- When the exporter states no rate, there is no estimate and you cannot tell from TOD whether the bytes are sampled.

If a router samples, export IPFIX or version 9 so the rate is stated. Version 5 from RouterOS does not state it.

### Compare with the interface counter

The router counts every byte that crosses an interface. Its flows should add up to nearly the same number. When they do not, the top talkers may be incomplete.

1. On **Traffic → Interfaces**, find the device and pick the interface in its chart.
2. Choose **Flows for** and the interface name under the chart. The Flows view opens for that interface and the time range the chart had.
3. Read the line "Flows account for …% of the interface counter in this window." When the figure is more than 5% away from the counter, the line is highlighted and adds "That is lower than the interface counter." or "That is higher than the interface counter."

How to read the figure:

- A complete export reads a little under 100%. Counters include link-layer headers and flows do not.
- Below 95% the flows account for less than the counter saw. TOD does not know why and names no cause. Possible reasons include FastTrack, traffic forwarded in hardware, which MikroTik documents as not exported, export packets that were lost, and sampled flows without a stated rate. Read the other coverage lines before you settle on one.
- Sampled flows are compared by their estimate.
- The newest four minutes are left out, because flow minutes are stored late.

**Show all interfaces** removes only the interface filter. The device and the time range stay as they are.

When there is no figure, the view says why.

- TOD cannot tie the interface name to a flow interface number for that range. It then shows all flows from the device and says "Not filtered to …" with one of the first two reasons below.
- TOD filtered to the interface and could not compare. It says "Not compared with the interface counter:" with one of the last two reasons below.

| Reason | Meaning | What to do |
| --- | --- | --- |
| Interface names are not linked to flow interface numbers. | TOD has not read this interface's number from the device. Devices polled over SNMP are not linked in this version. | Use a device polled as RouterOS. |
| This interface number was linked to its name after the window began. | RouterOS can give a removed interface's number to a new one after a reboot. TOD never applies a name to a time before it saw the number take that name. | Choose a range that starts later. |
| Too few interface counter readings in this window. | Fewer than five minutes of counter readings, or the counters did not move. | Choose a longer range. |
| The interface counter restarted in this window. | The device rebooted or the counter was reset. No figure is guessed across that. | Choose a range after the restart. |

What was checked: on a RouterOS 7.25.3 lab router the interface number matched between flows, SNMP and traps for ethernet, bridge and VLAN interfaces, including numbers above 9 and interfaces added later. PPP and other dynamic interfaces and hardware routers were not checked.

### In the terminal

Select a device and press **x** for its 25 largest groups of the last hour, with the same coverage lines. **s**, **d**, **c** and **a** switch between sources, destinations, conversations and applications. **e** lists one total per exporter and Enter opens the selected one. **r** reloads. Known loss is listed among the notes as in the web app: "TOD discarded flow detail in this window." and up to five periods. "Loss could not be read." means the server did not say, for example because it is an older version. The terminal reads when opened, when the grouping changes and on **r**, never on a timer. It has no interface filter.

## How long flows are kept

Flows are kept 30 days by default. Change it as for logs: **Connected services → Logs, traps and flows → Retention** on the **Traffic flows** row. See [Change how long events are kept](logs-and-traps.md#change-how-long-events-are-kept).

Storage runs out before days do on a busy exporter. This is an estimate, not a measurement. A stored row is estimated at 185 bytes, from a two-row sample that did not count indexes. At that size an exporter that fills its 1,000 rows every minute stores about 254 MiB a day, so the 2 GiB limit for an organization holds about eight such days, whatever the retention period says. Indexes take more space, so expect fewer days. Storage at full size has not been measured. When the limit is reached TOD removes the oldest day first.

Deleting a device deletes its flows.

## Limits

| Limit | Value |
| --- | --- |
| Formats | NetFlow 5, NetFlow 9 and IPFIX on UDP 2055. sFlow 5 on UDP 6343. |
| Detail | One row per source, destination, protocol and service port per minute. No individual flows, no packet contents. |
| Export packets | 200 a second from one exporter after 2,000 saved up, and 1,000 a second for an organization. Packets past the limit are refused. |
| Flow records | 6,000 a second from one exporter after 60,000 saved up. An exporter with no more than 30 records in a packet cannot reach this before the packet limit. Past it that exporter's packets are refused, and it shows less traffic than it carried. |
| Rows with addresses | 1,000 largest per exporter per minute |
| Collector memory | 20,000 conversations for one exporter, 200,000 in all. Ten exporters at their full share fill it. |
| Long flows | Bytes are divided over the minutes the flow lasted, at most its last hour |
| Delay | A minute is stored about two minutes after it ends. Flows that arrive later for that minute are stored as additional rows. |
| Time range | 7 days, or 24 hours for conversations |
| Groups shown | 25 in the web app and terminal, up to 100 through the API |
| Request time | 5 seconds, then "That took too long. Choose a shorter time range." |
| Retention | 1 to 90 days, default 30 |
| Storage | 2 GiB per organization |

What was checked: RouterOS 7.25.3 exports were captured from a lab router for versions 5 and 9 and IPFIX, with and without sampling, and TOD's decoding is tested against them. RouterOS does not export sFlow. sFlow is decoded to the specification and was not checked against a real device.

Also know:

- The service port is the well-known or below-1024 port when one side has one, otherwise the lower port.
- Interfaces are stored by number, as the exporter numbers them.
- Reading flows is recorded in the audit log as `flows_read`, at most once per reader per organization per 15 minutes. The record holds who and when, never addresses or what was asked.

## Reference

### API

`GET /api/tenants/{tenant_id}/flows/top` returns what the Flows view shows. Any member of the organization can read it. An API key needs the `flows:read` scope. No other scope includes it.

| Parameter | Meaning |
| --- | --- |
| `device_id` | The exporter. Without it the reply has one total per exporter and `by` is not accepted. |
| `by` | `source` (default), `destination`, `conversation` or `application` |
| `from`, `to` | Time range with a UTC offset. Default: the hour before `to`, and `to` defaults to now. At most 7 days, or 24 hours for `conversation`. |
| `interface` | An interface number. Keeps rows that entered or left through it. |
| `interface_name` | The name the interface counters are kept under. Needs `device_id` and cannot be combined with `interface`. If the name cannot be tied to a number for the whole range, nothing is filtered. |
| `limit` | 1 to 100 groups, default 25 |

With a device, the reply has a `coverage` object. It is null when the exporter sent nothing in the range.

| Field | Meaning |
| --- | --- |
| `first`, `last` | First and last minute with data |
| `total_bytes`, `other_bytes` | All bytes as the exporter sent them, and the bytes held in rows without addresses |
| `total_bytes_estimated`, `other_bytes_estimated` | The same two figures as estimates for a sampled exporter. Each is null when any row it adds up has no estimate, and when nothing is stored. A partial sum is never given. |
| `version`, `rate`, `rate_source` | The exporter's newest statement in the range. `rate_source` is `exporter` when it stated a rate, `unsampled` when it stated that it does not sample, and empty when it stated nothing. |
| `missing_packets` | Export packets that never arrived. Version 9 and sFlow number their packets. |
| `missing_flows` | Flow records that never arrived. Version 5 and IPFIX number their records. |
| `awaiting_template` | Data sets that came before their template |
| `unusable` | Flow records without an IP source and destination, which TOD cannot use |
| `datagrams` | Export packets received in the range |
| `last_seen` | When the exporter last sent anything in the range |
| `exporter` | The device ID that was asked for |
| `interface` | The number and name used as the filter, or null when nothing was filtered |
| `compared_with_interface_counter` | `ratio` is flow bytes through the interface divided by the bytes its counters added over the same minutes. When it is null, `reason` is one of the sentences in the table above. |

The answer also has `gaps`, beside `coverage`: up to 50 periods of counted flow loss in the range asked for, newest first, for this exporter and for the organization. Each has `source`, `from`, `to`, `dropped`, `reason`, `scope` and `device_id`, as in the [source health answer](logs-and-traps.md#api).

A request that runs longer than five seconds returns 503 with `Retry-After`.

Assigning a flow sender uses the same route as for logs, with `listener` set to `netflow` or `sflow`. See the [API table for logs and traps](logs-and-traps.md#api).
