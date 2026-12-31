# Work through an incident

An incident holds the alerts that belong to one event, together with what changed, what was logged and what fixed it last time. Open **Overview**, then **Incidents**. A super admin first chooses the organization in the header. An alert on the **Alerts** page also has an **Open incident** link.

Viewers can read incidents. Acknowledging, closing and writing notes needs the operator role.

## Start on Overview

Select an organization to see up to three open incidents with active alerts. TOD shows critical incidents first, then favors those affecting more devices. The oldest comes first in a tie. Open a row for the incident timeline or expand **Individual alerts** for the underlying alerts.

When several devices go offline, TOD may suggest an upstream device to check. For a processor alert on one device, **View traffic** opens that device’s traffic history. Traffic alone does not establish what caused the load.

Overview also shows the oldest outstanding RouterOS backup failure. Open it to check the router’s backups. A successful backup clears the notice for that router.

## What is one incident

TOD looks for new alerts every 15 seconds and places each one:

- An alert on a device that already has an open incident joins it.
- An alert that fires again within 15 minutes of recovering reopens the same incident.
- A device that goes offline joins the incident of a device on its path that went offline within the last 10 minutes.
- Devices with the same upstream device that go offline within 2 minutes of each other share one incident.
- Anything else starts a new incident.

"On its path" uses only the upstream device that you, or a connected service, set on the device page. Two devices that merely fail at the same time stay apart. Set the upstream of your devices so that a site that goes dark is one incident and not one for each device.

TOD does not name a cause. A title such as "gate went offline, with 9 devices behind it" says what was recorded.

An incident is **Open** while any of its alerts fires, **Recovered** when all have cleared, and **Closed** after 15 quiet minutes. Alerts held by a maintenance window do not keep an incident open.

## Read the page

| Answer | Where it comes from |
| --- | --- |
| **What happened** | The alerts, by what they say, with the time of the first and last |
| **Who is affected** | The devices with an alert, their sites, and whether each answers *now* |
| **What changed** | Configuration, firmware and upstream changes, and what people did in TOD, on these devices and the ones they are reached through. It goes back a day before the start, last change first. Changes that a router reports in its own log, such as "interface ether3 changed by sam", go back two hours. |
| **What helped before** | Verified fixes your team shared for incidents with the same kind of alerts in the last year, the same device first |

A configuration changed outside TOD appears when TOD next reads it, so its time can be later than the change. "No recorded change" means none was recorded, not that nothing changed. An earlier fix is a lead. Check that it is the same fault before you repeat it.

The **Timeline** runs from 15 minutes before the start to 15 minutes after the end. It shows alerts, changes, planned work, notes, warnings, errors, reported changes and link changes from logs, traps, and periods in which log events were lost. Repeated log lines are one row with a count. Tick a kind or choose a device to narrow it. With a row selected, **j** and **k** move, **Enter** opens the original, and the row shows the time in UTC.

A long incident is cut short at 200 rows of each kind, and the page says so. Alerts and changes are never dropped to make room for logs. The device's own **Logs** tab has every message.

## Act on it

- **Acknowledge** marks every firing alert of the incident as seen. New alerts still arrive unacknowledged.
- **Close incident** ends it now. Alerts that still fire stay on the **Alerts** page and are not acknowledged by this.
- **Incident notes** holds what your team writes. When an alert has recovered, tick **I verified this resolution** and share the note. It then appears under **What helped before** next time.

Do not put passwords or raw configuration in a note.

## Limits

- Incidents are not sent to notification channels. The alerts in them are, as before.
- The terminal app and the companion do not show incidents in this version.
- Traffic flows and service check results are not in the timeline. An alert from a service check is.
