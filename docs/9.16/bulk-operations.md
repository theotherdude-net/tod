# Bulk changes in 9.16

Select the organization first. An operator or administrator using a personal session can prepare and control their own runs. Bulk Commands and Batch Config accept up to 200 distinct RouterOS devices per run. Use smaller groups for higher-risk work. Take backups and try one device first.

1. Choose **Bulk Commands** for a RouterOS API command such as `/system/resource/print`. For structured changes, open `/batch-config` directly. It stays out of the sidebar because direct edits have no automatic rollback.
2. Select targets, specify the command or change, then choose **Prepare review**. Preparation makes no configuration writes. Check the command, per-device results and upstream warnings. Do not put secrets in commands or comments. The run creator can read the saved inputs and output.
3. Type the **pending** count and confirm. Offline devices and targets without a successful configuration preview are excluded. A device that goes offline before dispatch is skipped. Consider doing gateways in a separate window after their dependents.
4. Leave the page if needed. Return to the same organization and wizard, then open **Recent runs**. The selector shows up to 25 runs with active work first. Expand a bulk audit entry for a read-only report. Only the creator can open the details while authorized.
5. **Pause** and **Abort** take effect between devices. Abort does not undo prior writes. Check any unknown result on the device, then type the remaining count to **Resume**. Resume skips attempted devices. Start a new review for a device that needs another attempt.

## What a difference means

- **Batch Config** reads the relevant menu before confirmation and again before writing. DNS shows previous and requested fields. Adds show the requested fields and the number of exact matching rows. Existing matches are left alone. Only selected fields or matches are compared. Other changes in the same menu may go unnoticed.
- A changed baseline pauses the run. After a write, TOD reads the menu again. **Verified** means the requested fields or match count were observed. RouterOS normalization can produce an **unverified** result. Inspect the device before continuing. An **unknown** result could mean the router accepted the change but the response was lost.
- **Bulk Commands** reports execution and up to 16,384 characters of output per device. Arbitrary commands do not have a predicted configuration diff. **Config Editor** shows proposed add and edit fields and sends changed values only. These direct operations do not use safe mode.
- **Templates** retain per-device rendering and safe mode. After a commit, open **Compare compact exports** to compare the pre-push backup with a fresh export. A committed change remains committed if comparison fails. Header comments are ignored, unrelated concurrent changes may appear, and omitted secrets cannot be verified. Comparison skips empty exports and exports over 500,000 characters or 5,000 newlines. Output is capped at 65,536 characters plus a truncation notice. Treat export differences as sensitive.
- **Firmware** shows current and target versions. Check post-upgrade version verification separately.

## Gateway impact

The web reviews for commands, batch configuration, templates and firmware follow recorded upstream links and enabled WireGuard target-to-peer mappings in the organization. Counts include nested downstream devices, even if unselected. Cycles and duplicate paths do not inflate an individual gateway's count. Lists show up to 50 names per gateway. An empty result cannot rule out missing dependencies, alternate routes or a shared power failure.

Bulk Commands and Batch Config recheck the impact at confirmation and before each target. Prepare a fresh review if dependencies change. Template and firmware warnings are web preflight checks only. Recheck topology before a scheduled window.

## Recovery and storage

Run migrations 062 and 063 before starting the updated API. PostgreSQL checkpoints each device. OpenBao Transit protects saved plans, output, batch evidence and template differences. Keep PostgreSQL and the corresponding tenant keys together in recovery planning. Audit entries have their own retention.

After an API restart, pending work continues and interrupted preview reads can repeat. A bulk write with no result after two minutes becomes unknown and pauses remaining work. Runs expire after 24 hours for execution. Terminal bulk records are eligible for cleanup after 30 days. Template comparisons belong to their push jobs.

Template and mass firmware workers record a heartbeat every 30 seconds. After five minutes without a heartbeat, the periodic recovery check marks an interrupted operation failed with unknown outcome and pauses remaining jobs. It also pauses abandoned pending groups and missed mass upgrade starts. Future firmware timers are rearmed. Verify actual versions or configuration before resuming. There is no guarantee of exactly-once delivery to a router.

### Checking an interrupted rollout

1. Open the rollout and note the affected device, last phase and time. Allow five minutes from the last heartbeat plus up to one minute for the next recovery check.
2. For a template, inspect the running configuration against the pre-push backup. A router can commit the change before TOD saves the result. Repeating an add command could create a duplicate.
3. For firmware, check the running version, installed packages and file list before rebooting. An interrupted transfer can leave a hidden `.tod-<attempt>-<index>.part` file and `.tod-firmware-upgrade` directory. Use SFTP with hidden files visible. Confirm the worker is stopped and identify the files belonging to that attempt before removing its partial file and empty lock directory. Never remove unrelated files. If installable NPKs are present, verify the full package set before any reboot.
4. Check that the other targets are paused. Resume only the untouched targets after reviewing the outcome, or abort the rest. A failed job marked **Outcome unknown** needs a separate decision after inspecting the device.

### Repeatable database check

From `backend`, set `TOD_EMPTY_TEST_DB` to a disposable PostgreSQL asyncpg URL and run `.venv/bin/python -m pytest -q tests/isolated/test_rollout_restart.py`. The test uses temporary tables and runs recovery twice. It covers each active phase and a second organization with a matching rollout ID and fresh heartbeat. It does not contact routers.
