# Get alerted

An alert rule watches one reading on your devices and opens an alert when it crosses a limit. A notification channel is where TOD sends the news. A maintenance window keeps planned work from paging anyone. Use this page to set up all three and to work through the alerts that come in.

Viewers can read alerts and rules. Changing rules, channels and maintenance windows needs the operator role. A super admin first selects the organization in the header.

Logs, traps and traffic flows do not open alerts in this version.

## Send alerts somewhere: add a channel

Without a channel an alert still appears on the **Alerts** page. Nobody is told.

1. Open **Alert rules** and find **Channels**.
2. Choose **Add Channel** and choose its kind.

   | Kind | You enter |
   | --- | --- |
   | Email | The SMTP host, user name and password of your mail server, whether to use TLS, the sender and the recipient |
   | Webhook | A URL. TOD posts the alert to it. |
   | Slack | A Slack incoming webhook URL |

3. Save it, then send a test from the channel's row.

"The test was sent." means the mail server or the URL accepted the test. For email, look in the inbox as well: accepted is not the same as delivered. A test that fails gives its reason beside the channel.

Your system administrator may restrict where notifications can go. If a test to a correct address fails, ask whether the destination is approved. Test every channel again after an upgrade.

## Create a rule

1. Open **Alert rules** and choose **Add Rule**.
2. Choose what it **Applies to**: the entire organization, one site, one device group or one tag.
3. Choose the **Metric**, the **Operator** and the **Threshold**.

   | Metric | Reading |
   | --- | --- |
   | CPU Load (%) | Processor load |
   | Memory Used (%) | Memory in use |
   | Disk Used (%) | Storage in use |
   | Temperature | The device's temperature reading |
   | Signal Strength (dBm) | Wireless signal |
   | CCQ (%) | Wireless connection quality |
   | Client Count | Connected wireless clients |

4. Set **Duration (consecutive checks)**. With 3, the reading must be over the limit on three polls in a row before the alert opens. One good reading starts the count again. A higher number means fewer false alarms and a later alert.
5. Choose the **Severity**: critical, warning or info.
6. Under **Tell**, tick the channels that should hear about it.
7. Choose **Preview matches** to see which devices would match now, then save. Link health rules have no preview: see [alert on link health](#alert-on-link-health).

The preview uses the latest readings from the last 10 minutes. It ignores the duration, overrides and maintenance, and it sends nothing. It answers "is my threshold sensible", not "who will be paged".

Each organization also has a default rule, **Device Offline**, marked "(default)". You can choose its channels. With none ticked it tells every channel, unlike other rules.

### What you should see

The rule is in the list with its condition and is enabled. When a device crosses the limit for the set number of polls, an alert appears on the **Alerts** page and each ticked channel gets a message. When the reading returns to normal the alert closes by itself and moves to **History**.

### When it does not work

| What you see | What it means |
| --- | --- |
| A device is over the limit and no alert opens | The duration has not been reached yet, the rule is disabled, the rule's scope does not include the device, or the device is not being polled. Compare with **Preview matches**. |
| An alert opened and nobody was told | The rule has no channel ticked, the device was in a maintenance window, or the alert is flapping. |
| An alert opens and closes again and again, and notifications stop | Flapping. After five changes of state in ten minutes TOD stops notifying for that rule and device, and keeps recording. Raise the duration or move the threshold. |
| "Preview unavailable. Retry before saving." | The preview could not be loaded. Try it again before you save, so you know what the rule matches. |

## Alert on link health

Three metrics in the **Metric** list watch the interfaces of a device. They are the findings of [link health](link-health.md): how often a link went down, whether errors keep rising, and whether a link runs slower than usual. Each is measured over the last 15 minutes on the worst interface of each device.

| Metric | Reading |
| --- | --- |
| Link-downs in 15 minutes | How many times an interface went down |
| Intervals in a row with link errors rising | How many polls in a row the error count grew |
| Link speed below its 24-hour median (%) | How far below its usual speed an interface runs. A new rule starts at >= 10 |

Every organization has one default rule for each, marked "(default)" in the rule list: "Link-downs in 15 minutes >= 3 for 1 check", "Intervals in a row with link errors rising >= 3 for 1 check" and "Link speed below its 24-hour median (%) >= 10 for 1 check". They are warnings with no channel ticked, so they open alerts and notify nobody until you tick a channel. A default rule cannot be deleted. Disable it to turn it off.

These rules differ from the others in three ways.

- Only **>** and **>=** are offered.
- A healthy link measures zero, so a rule that is true at zero is refused: "A healthy link measures zero, so this rule would always be true. Raise the threshold."
- There is no **Preview matches** button. The form says "There is no preview for link health rules. The device page shows the values." Look at the [**Link health** panel](link-health.md#read-the-panel) in the device's **Traffic** section.

The duration counts differently too: "Alert fires when the 15-minute measure passes the threshold on this many checks in a row."

A device that TOD cannot measure does not open one of these alerts. Over SNMP, TOD reads link state and speed, not errors, so the errors rule never opens or clears an alert for such a device. Link-downs on an SNMP device are counted only from the traps and log lines it sends to TOD. See [receive logs and traps](logs-and-traps.md).

This section was read from the code. The RouterOS readings behind these metrics were not checked on a router.

## Alert on a whole site

A threshold rule looks at one device. A site rule looks at a site as a whole. Use it for "a quarter of this tower is down".

1. Open the site and its **Alerts** tab.
2. Choose **New rule**, give it a name and choose what to **Watch for** and the threshold.

   | Watch for | Fires when |
   | --- | --- |
   | Share of devices offline | More than this share of the site's devices is offline |
   | Number of devices offline | More than this number of the site's devices is offline |

3. Choose **Save**.

TOD checks site rules every 5 minutes by default. A condition must hold on two checks in a row before the alert is confirmed, so expect up to about 10 minutes.

Site alerts are listed on the site's **Alerts** tab with the rules. The site rule code sends nothing to notification channels in this version: someone has to look.

Two more rule types exist for one sector of a site: the sector's average signal over the last 10 minutes, and a drop in its client count compared with an hour earlier. The web form on the site page does not offer them. They can be created through the API only.

## Work through alerts

Open **Alerts**. The first tab lists alerts that are open now.

- **Find** an alert by device, site, rule or message, or filter by severity and by acknowledgement. Sort newest or oldest first.
- **Acknowledge** an alert to show others that someone is on it. Acknowledging does not close it. You can select several and acknowledge them together.
- **Silence** an alert for 15 minutes, 1 hour, 4 hours, 8 hours or 24 hours when you know about it and do not want to hear more for a while.
- **Maintenance** lists alerts that are open on devices inside a maintenance window.
- **History** lists past alerts with when each fired and when it resolved.

"No active alerts" with planned work under way is expected: look under **Maintenance**.

## Alerts of every organization

A super admin sees the alerts of all organizations in one list: choose **All organizations** in the header and open **Alerts**. Each row names its organization, and search, filters, sorting, maintenance and history work as they do for one.

Acknowledging or silencing acts in the organization of that alert. When you acknowledge several at once and one is refused, the others still go through. The refused alert stays selected and is named.

The list covers up to 200 organizations and the first 1,000 alerts in the order you chose. Filter, or choose an organization, to reach the rest. Incidents, alert rules and channels still need one organization.

## Plan maintenance

A maintenance window is a period during which alerts on the chosen devices do not notify.

1. Open **Maintenance** and create a window. From the device list you can also tick devices and choose **Maintenance**.
2. Give it a name, a **Start** and an end.
3. Choose the devices, or **All Devices**.
4. Leave alert suppression on. Add notes if you like, such as the reason or a ticket number.
5. Choose **Create Window**.

During the window TOD still polls and still records every alert and every recovery. Those alerts are on the **Maintenance** tab of the **Alerts** page. An alert that first opened during the window and is still open when the window ends is delivered then. One that opened and recovered inside the window is never sent.

A window has one start and one end. Windows do not repeat: create a new one for each period.

## Limits

| Limit | Value |
| --- | --- |
| Rule scope | The organization, or one site, one device group or one tag |
| Condition | One metric, one comparison (`>`, `<`, `>=`, `<=`), one threshold |
| Duration | Counted in polls, not minutes. The time it stands for depends on how often the device is polled. |
| Flapping | Five changes of state in ten minutes stop notifications for that rule and device |
| Silence | 15 minutes to 24 hours |
| Preview | Readings from the last 10 minutes |

## API

An API key with `alerts:read` can read alerts and rules. One with `alerts:write` can change rules and channels and resolve alerts. See [API keys](api-keys.md) and the [route list](api-key-routes.md).
