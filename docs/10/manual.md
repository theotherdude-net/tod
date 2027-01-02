# The Other Dude 10 manual

Each page starts with the task: what the feature is for, the steps, what you should see afterwards and what it means when you do not. Limits and API details come last. Pages say what was tested and what was not.

## New in version 10

| Page | For | Covers |
| --- | --- | --- |
| [Receive logs and traps](logs-and-traps.md) | Operators and organization administrators | Sending syslog and SNMP traps from a router, assigning the sender, reading stored logs, source health, what "dropped" means, retention |
| [Traffic flows](traffic-flows.md) | Operators and organization administrators | Exporting flows from a router, assigning the exporter, reading the Flows view and its coverage lines, sampling, comparing with the interface counter |

Both need the optional collector. It is off by default.

## Everyday work

| Page | For | Covers |
| --- | --- | --- |
| [Add and organize devices](devices.md) | Operators and organization administrators | Device credentials, [RouterOS SSH keys](devices.md#set-up-a-routeros-ssh-key), adding devices, sites and deletion |
| [Get alerted](alerts.md) | Operators | Notification channels, alert rules, working through alerts, maintenance windows |
| [Work through an incident](incidents.md) | Everyone who answers alerts | What happened, who is affected, what changed and what helped before |
| [Link health](link-health.md) | Operators | Which interfaces of a device are flapping, collecting errors or running slow, and the alert rules for them |
| [Reach a device remotely](remote-access.md) | Operators | SSH and WinBox in the browser, the operator terminal |

## Names on screen and in the API

Version 10 renamed five things on screen. The API, its paths and its field names keep the older words.

| On screen | In the API |
| --- | --- |
| TOD API keys | `api-keys` |
| Device credentials | `credential-profiles`, `credential_profile_id` for polling and `ssh_credential_profile_id` for SSH from V10.0.1 onward |
| SNMP collection templates | `snmp-profiles` |
| Remote pollers | `agents`. The program you install is still called the agent, and so are its command and files. |
| Connected services | The page's address is still `/integrations` |

In **Add Device**, choose **Use a device credential** for polling. The optional **SSH key** selects the login used by the browser SSH terminal and device jobs.

## For the system administrator

| Page | Covers |
| --- | --- |
| [Install, upgrade and back up TOD](install-and-upgrade.md) | Which procedure to use for each job, and what version 10 adds to a backup |
| [Run the collector](collector.md) | Turning the collector on and off, broker grants, ports, isolation checks, the remote agent and WireGuard paths |
| [Telemetry storage and recovery](telemetry-recovery.md) | What a backup holds, cleanup, broker permissions |
| [Forward services over WireGuard](wireguard-services.md) | Reaching devices behind a WireGuard peer |
| [Local AI companion (experimental)](local-agent.md) | Connect an AI client to a running TOD server and verify read-only access |
| [API keys](api-keys.md) | Creating a key, choosing scopes, replacing and revoking it |
| [API key permissions](api-key-routes.md) | Each method and path that accepts an API key, and its scope |

See [UniFi](unifi.md), [Proxmox VE](proxmox.md) and [remote pollers](remote-agent.md) to connect other systems. To move an existing inventory, use [Import from The Dude](dude-import.md). Review [licensing](licensing.md) before adding customer networks. The [operator terminal](../9.16/terminal.md) and [user guide](../USER-GUIDE.md) cover additional workflows.
