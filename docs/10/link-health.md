# Link health

Link health tells you which interfaces of a device are misbehaving right now, without reading counters yourself. It looks at the last 15 minutes of what the device reported and names what it found.

It is in the device's **Traffic** section, in the **Link health** panel, and reads again every minute while you look at it. With an API key it needs the `devices:read` scope.

## Read the panel

The line at the top sums it up. The table below has a row for each interface.

| Summary line | Meaning |
| --- | --- |
| "1 of 3 interfaces have findings: ether3 flapping." | The interfaces with a finding, and which finding. |
| "No findings on 2 interfaces." | TOD measured something on these and none of it is a finding. |
| "Nothing is known for 2 interfaces." or "Nothing is known for 1 other." | TOD could work out no measure for these. This is not the same as no findings. |
| "1 interface had no readings." | The device has this interface and sent nothing about it in the window. |

| Column | Meaning |
| --- | --- |
| Link | "Up", "Down" or "Unknown" |
| Speed | The link speed in Mb/s. With a speed drop it also shows the median. |
| Errors, FCS errors, Drops, Link-downs | Growth in the last 15 minutes |
| Findings | What TOD found, "None", or which measure is not known |

### The three findings

| Finding | On the screen | Meaning |
| --- | --- | --- |
| Flapping | "Flapping: 3 link-downs" | The link went down 3 or more times in 15 minutes. |
| Errors rising | "Errors rising: 3 intervals in a row" | Errors grew between polls 3 or more times in a row. Where the device gives packet counts, the growth must also be more than one error in ten thousand packets. |
| Speed drop | "Speed drop: 90% below the 24-hour median" | The speed is 10% or more below its usual speed, which is the median of the previous 24 hours. A gigabit port that came back at 100 Mb/s is the usual case. A smaller difference is not a finding. |

TOD names the finding and gives no cause.

For flapping TOD uses the device's own link-down counter where it has one, so a link that drops and returns between two polls is still counted. Link-down traps and log lines the device sent to TOD count too. A trap and a log line about the same interface within 5 seconds are one link-down. TOD takes the larger of the two counts, not their sum. "2 link-downs could not be tied to an interface." means an event did not name an interface TOD knows.

After a long quiet stretch, errors rising can be reported one poll later than the poll that would first have shown it.

### "Not known" is not zero

A device does not always report every counter. Where TOD could not work a measure out, the cell says "not known" and the Findings cell says, for example, "Errors rising not known". TOD never shows a zero it did not measure. An interface that reads "not known" for errors may have errors.

A counter that restarts, wraps around or falls after a reboot makes that interval unknown. TOD does not report the jump as a burst of errors.

### What the messages mean

| What you see | Meaning |
| --- | --- |
| "No link health readings from this device in the last 15 minutes." | The device sent nothing in the window. |
| "No link readings in the last 15 minutes" on a row | The same, for one interface. |
| "Link health could not be read." | The request failed. This is not the same as no findings. Choose **Retry**. |
| "Could not refresh. Showing what TOD reported at …" | The last refresh failed and you are looking at older data. |

## What each kind of device provides

| Reading | RouterOS | SNMP |
| --- | --- | --- |
| Errors, discards, packets | Yes in the code. Not checked on a router. | Not with the built-in SNMP collection templates. Only with a custom one that includes those columns. |
| Link-down count | Yes in the code. Not checked on a router. | No |
| Frame check errors | Ethernet ports, in the code. Not checked on a router. | No |
| Speed | No | Yes |

Over SNMP, TOD reads link state and speed. Errors and drops are shown as "not known", and the errors rule never opens or clears an alert for such a device. Flapping is counted only from the traps and log lines the device sends to TOD. A device that sends neither shows "Flapping not known": nothing is watching its links for flapping. To watch them, have the device send traps or logs to TOD. See [receive logs and traps](logs-and-traps.md).

Speed drop works only where TOD reads the link speed, which in this version is over SNMP.

Speed drop is meant for wired links. A wired port reports the speed it negotiated, which changes only in large steps. A reading 10% or more below the usual speed then means the link came up slower or a bundle lost a member. An interface that reports its current radio or line rate changes speed in normal use, and will show speed drops that are not faults. That last point follows from the code; it was not seen on a device.

A device that is linked to a controller, where TOD uses SNMP only to read extra port counters, gives TOD interface names and traffic only. It has no link health readings at all, not even link state or speed.

## Get alerted

Each finding is an alert rule. Every organization has three default rules, marked "(default)" under **Alert rules**. They are warnings with no notification channel, so they show in the alert list and send nothing until you tick a channel on the rule.

| Default rule | Fires when |
| --- | --- |
| Link-downs in 15 minutes >= 3 for 1 check | An interface went down 3 or more times |
| Intervals in a row with link errors rising >= 3 for 1 check | Errors rose 3 or more times in a row |
| Link speed below its 24-hour median (%) >= 10 for 1 check | An interface is 10% or more below its usual speed |

A rule looks at the worst interface of each device. Change the threshold to tune a rule, or disable it to turn it off. A default rule cannot be deleted. To make your own, see [alert on link health](alerts.md#alert-on-link-health). Maintenance windows hold these alerts like any other.

## Limits

| Limit | Value |
| --- | --- |
| Window | The last 15 minutes |
| Usual speed | The median of the previous 24 hours |
| Speed drop | Only for devices polled over SNMP in this version |
| Slow polling | "Errors rising" needs errors to grow across three intervals in a row. That takes four polls inside the 15 minutes the page looks back over, or five after a long quiet stretch. At a 5-minute polling interval four polls span the whole 15 minutes, so do not rely on errors rising there. Flapping is still reported, and the error and drop counts are still shown. This is worked out from the rule; no test runs at a 5-minute interval. |
| History | Kept for 14 days |
| Not shown | Duplex and the time of the last change |

## What was checked

This page was written from the code. The RouterOS readings were not checked on a RouterOS 6 or 7 router. The panel was not seen against a real device.

## API

| Action | Route | Scope |
| --- | --- | --- |
| Link health of one device | `GET /api/tenants/{tenant_id}/devices/{device_id}/link-health` | `devices:read` |
