# API keys

An API key lets a script, an integration or an AI agent call TOD without a person signing in. A key belongs to one organization and can do only what its scopes allow. Use this page to create a key, choose its scopes, replace it and revoke it.

Only an organization administrator or a super admin can manage keys, and only while signed in. A key cannot create or revoke keys.

## Create a key

1. Open **Settings → TOD API keys**. A super admin first selects the organization in the header.
2. Choose **Create TOD API key** and give the key a name that says who uses it and for what.
3. Under **Permissions**, tick only the scopes the task needs. Write access does not include read access: a key that enrolls devices and then lists them needs both `devices:write` and `devices:read`.
4. Set an **Expiry date**. It is optional, and a key without one works until it is revoked. Use one key with its own expiry for each agent and task.
5. Choose **Create Key**. TOD shows the full key once. Copy it into a secret manager or a file only its user can read. TOD stores a hash of the key, so nobody can show it to you again.

### What you should see

The key appears in the list with its name, the first characters of the key, its scopes, its expiry or **Never**, when it was last used, and the status **Active**. Creating a key is recorded in the audit log with its name, prefix, scopes and expiry, never the key itself.

### Use the key

Send it as a bearer token to your own TOD address over HTTPS, with the organization's ID in the path:

```
GET /api/tenants/{tenant_id}/devices
Authorization: Bearer mktp_…
```

Send no session cookie with it. Keep the key out of prompts, URLs, command arguments and logs. Give an agent the place where the key is stored, not the key.

### When it does not work

| Reply | Meaning | What to do |
| --- | --- | --- |
| 401 | The key is missing, mistyped, expired or revoked. | Check the status in the list. Create a new key if needed. |
| 403 "API key missing required scope: …" or "API key lacks a required scope." | The key is valid and lacks the scope this route needs. | Create a key with that scope. A key's scopes cannot be changed afterwards. |
| 403 "API key organization mismatch." | The organization in the path is not the key's organization. | Use the key's own organization ID. |
| 403 "This operation requires a user session." | The route accepts a signed-in person only. It is not in the [route list](api-key-routes.md). | Have a person do it. No scope opens it. |

## Choose scopes

| Scope | Allows | Take care |
| --- | --- | --- |
| `devices:read` | Listing devices, sites, device credential names, metrics and inventory | |
| `devices:write` | Enrolling and changing devices | |
| `config:read` | Reading device configuration, backups, schedules and templates, and previewing a restore | A backup can hold secrets. |
| `config:write` | Changing configuration, schedules, restores | Restores and edits change routers. |
| `alerts:read` | Reading alerts, rules and incident evidence | |
| `alerts:write` | Changing rules and channels, resolving alerts | |
| `firmware:write` | Reading firmware status, and starting, pausing, cancelling and retrying upgrades | Upgrades restart routers. There is no separate read scope for firmware. |
| `logs:read` | Reading [stored logs and traps](logs-and-traps.md) | Log text can hold passwords or keys a device logged. |
| `flows:read` | Reading [traffic flows](traffic-flows.md) | Shows who talked to whom. |
| `msp:evidence` | Evidence for one site | See below. |

This table is a summary. The exact method and path each scope opens is in the [route list](api-key-routes.md), which is checked against the running routes by a test. No scope includes another: `logs:read` and `flows:read` come with nothing else, and nothing else comes with them.

Some things no key can do: managing keys, the health, retention and sender routes for logs, traps and flows, and anything else that is not in the route list.

**MSP evidence for one site.** Tick **Grant MSP evidence access to one site**, choose the site and set an expiry date. This kind of key must have exactly one site, a future expiry and no other scope. The key expires at midnight UTC on that date.

Tools that ship with TOD need these scopes on a key you create for them:

| Tool | Scope |
| --- | --- |
| Local companion's `device_logs` tool | `logs:read`, in addition to the companion's other scopes |
| Standalone terminal gateway, stored logs (**o**) | `logs:read` |
| Standalone terminal gateway, flows (**x**) | `flows:read` |

The terminal bundled with a regular installation uses the signed-in operator's permissions and needs no key.

## Replace or revoke a key

To replace a key without an outage:

1. Create the new key with the same scopes.
2. Put it where the script or agent reads its key, and check that a request succeeds.
3. Revoke the old key.

To revoke, choose **Revoke** on the key's row and confirm with **Revoke Key**. Requests with that key are refused at once. Revoking cannot be undone. The key stays in the list with the status **Revoked**, and the revocation is in the audit log.

Revoke a key at once if it may have been exposed. Do not wait for its expiry.

## Limits

| Limit | Value |
| --- | --- |
| Organization | One per key. A key never reaches another organization. |
| Scopes | Fixed when the key is created |
| Expiry | Optional, by date. Required for MSP evidence keys. |
| Seeing the key again | Not possible. Only the first characters are kept for the list. |
| Last used | Updated at most once a minute |

For the request examples and the boundaries for AI agents, see [agent access](../API.md#ai-agent-access).
