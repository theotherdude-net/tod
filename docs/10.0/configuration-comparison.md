# Compare configuration backups

In the device backup timeline, select a starting revision and then the revision to compare against it. Both must contain `export.rsc`. Choose **Compare selected**. Check the revision IDs above the comparison to confirm the order.

**Split** shows the two exports side by side. **Unified** puts removed lines (−) and added lines (+) in one list. Press Tab to reach either button and Enter to switch views. Switching views reuses the loaded exports.

**No configuration changes** means the text matches, including when both exports are empty. A download error leaves the comparison unresolved. Retry after checking access to both revisions. If the comparison times out, download each `export.rsc` from the timeline and compare the files on a trusted local machine. Protect downloaded configuration files as sensitive data.
