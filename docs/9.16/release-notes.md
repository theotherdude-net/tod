# The Other Dude 9.16.0

9.16 is the final 9.x feature release. It brings UniFi and Proxmox monitoring into the fleet view, adds an SSH operator terminal and makes RouterOS backup history easier to verify.

## Before you upgrade

1. Take a [complete system backup](../DEPLOYMENT.md#backup-and-restore). Keep the database, OpenBao data, environment file and Git backup store together. Confirm you can download a known RouterOS export and binary backup before replacing containers.
2. Follow the [manual upgrade procedure](../DEPLOYMENT.md#updating). Use matching release files and images, including the updated WireGuard build. Preserve existing storage and local settings. Run migrations through **067** before starting the new API.
3. Check device timestamps and interface graphs. Download the same backup files again. A database record alone cannot recover a missing Git revision.
4. Review organization ownership and existing customer accounts in [About and Users](licensing.md). Existing accounts retain their internal classification until you change it.
5. Check API key owners before upgrading. Keys require an active operator or organization administrator in the same organization, or an active system administrator. Demoting the owner to viewer disables all their keys, including read-only keys. Revoke keys permanently if you plan to restore the role later.
6. Add the SMTP server and port to the organization's `NOTIFICATION_DESTINATIONS` before testing an email channel. For internal hostnames, include the approved IP addresses. Tests use the same destination rules as delivery.

## Changes for operators

- **Remote WinBox.** Operators and organization administrators can list, inspect and close only their own remote desktops. System administrators can manage other users’ desktops within the selected organization and device.

- **Fleet monitoring.** Connect UniFi through the local Network API or Site Manager. Add SNMP to collect individual interface graphs. Monitor Proxmox hosts and guests, with guest alerts by email or webhook.
- **Polling and traffic.** Choose an adaptive polling profile per device. Existing devices keep their server interval until you opt in. Historical traffic views use rollups for longer ranges. The remote Rust agent supports SNMPv3.
- **Incidents.** Map clusters show affected devices as their status changes. Maintenance suppresses notifications. If a device goes offline during maintenance and stays down, the fault becomes actionable when maintenance ends.
- **RouterOS changes.** Review configuration differences and gateway impact before dispatch. Reopen recent bulk runs after a restart and check uncertain outcomes before retrying. See [bulk operations](bulk-operations.md).
- **Backups.** Config Backups offers individual export and binary downloads for available revisions. The Git store persists across API container replacement. Missing revisions are identified separately.
- **Terminal and search.** Register a public key under **Settings → Terminal access** for the [bundled SSH terminal](terminal.md). RKS search runs locally. Monitoring works without a model.

## Licensing

Community covers up to 250 devices on your own or affiliated networks. New Commercial licenses cost $499 once and include 12 months of updates. Existing Lifetime keys keep their original terms. Managing customer networks requires an MSP license starting with the first customer. See [pricing, access rules and email support](licensing.md).

[9.16 operator guide](README.md)
