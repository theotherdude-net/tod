# Scheduled RouterOS backups

For each scheduled minute in UTC, the API workers use Redis to decide which worker may start a backup for each device in its organization. Manual backups and the backup taken before a restore use their existing paths. The Go poller still collects configuration snapshots independently.

If Redis cannot confirm ownership within ten seconds, the affected scheduler logs **Scheduled backup claim failed** and skips the batch. A worker that stops after claiming a device can also miss the backup. A timeout during capture does not trigger a second automatic attempt for that minute.

Check **Fleet Health** for missed backups. Check the device history and confirm there is no active capture before starting a manual backup. Verify the resulting files. The next scheduled minute is independent.

Keep API workers on the same Redis instance with synchronized clocks. Claims expire after two minutes. Losing Redis data, running older API workers alongside the new ones or changing clocks can invalidate duplicate protection during that window. Schedule upgrades outside backup windows.
