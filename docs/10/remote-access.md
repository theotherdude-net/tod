# Reach a device remotely

TOD can put you on a router without a VPN client on your workstation and without the router being reachable from where you sit. The connection runs from the TOD server. Use this page to open a shell or WinBox on a device, and to work in TOD itself from a terminal.

| You want | Use | You need |
| --- | --- | --- |
| A command line on the router | [SSH in the browser](#ssh-in-the-browser) | A browser |
| WinBox, with nothing installed | [Remote WinBox](#remote-winbox-in-the-browser) | A browser |
| The fleet in a terminal: status, charts, logs, flows | [Operator terminal](#operator-terminal) | An SSH client and a key |

Opening SSH or WinBox on a device needs the operator role. An API key cannot open any of them: they need a signed-in person.

A device behind a WireGuard peer must first have its services forwarded. See [forward services over WireGuard](wireguard-services.md).

## SSH in the browser

In V10.0.1, open **More actions → Edit device** to check the **SSH key**. **Use RouterOS login** uses the router’s existing login. [Assign a separate SSH key](devices.md#set-up-a-routeros-ssh-key) if the router requires one. WinBox continues to use the RouterOS login.

1. Open the device and choose **SSH**.
2. Work in the shell. TOD signs in with the credentials saved for the device.
3. Log out cleanly, for example with `quit` on RouterOS. The terminal closes and you are back on the device page.

If the connection drops you see "Connection dropped" or "SSH session interrupted". Choose **Reconnect** for a new shell or **Close SSH** to dismiss the terminal. "Authentication failed" means the router refused the saved sign-in: check the device's credentials.

## Remote WinBox in the browser

TOD starts a WinBox session on the server and shows its window in your browser tab.

The monitoring account in the installation guide can poll the router but cannot open WinBox or SSH. Check the saved device or profile login for the required RouterOS permission. WinBox also needs a trusted route to TCP 8291 on the router. A working API connection alone does not test the WinBox port. Keep it off the public internet.

This needs the WinBox worker, a separate service of the installation. The API asks that service to start each session, so without it no session can start. If **Remote** never gets past preparing the session, ask your system administrator whether the worker runs. Its shared secret is `WINBOX_WORKER_TOKEN` in the [configuration reference](../CONFIGURATION.md).

1. Open the device and choose **WinBox**.
2. Wait while TOD prepares the session. You see "Requesting session..." and then "Provisioning WinBox container...". This usually takes a few seconds. On a busy server it can take up to 90 seconds.
3. Work in WinBox. The session opens expanded to fill the tab. **Minimize** and **Maximize** change the view without ending it.
4. Choose **Close session** when you are done.

| What you see | What to do |
| --- | --- |
| "Session active but display unavailable" | Choose **Reconnect**. It retries the display without starting another session. |
| No desktop after 30 seconds | TOD refreshes your sign-in and reloads the display once by itself. If that does not help, choose **Reconnect**. |
| "Session failed to provision" or "Failed to create session" | The session could not be started. Try again. If it keeps failing, use **Reset remote sessions** and tell your system administrator. |

A session that is left open ends by itself: by default after 10 minutes without activity, and after 2 hours in any case. Close sessions you are not using. Each one holds a connection to the router.

The saved SSH account and the WinBox login can have different permissions on the router. A working SSH session does not prove that WinBox login is allowed.

## Operator terminal

This key identifies you to TOD. Register your public key here and keep its private half on your workstation. The [router SSH key](devices.md#set-up-a-routeros-ssh-key) is managed separately under **Device credentials**.

The operator terminal is TOD in a text interface over SSH: devices, alerts, traffic charts, stored logs and flows, for one organization per login. It reads through the same permissions as the web app. It is a view of TOD, not a shell on a router.

### Set it up

1. Sign in to the web app. If you work in several organizations, select the one you want.
2. Open **Settings → Terminal access**. Enter a key name, paste one OpenSSH public key from a `.pub` file and choose **Add SSH key**. Keep the private key on your workstation.
3. Copy the displayed command. With the default address (`127.0.0.1`, port `2222`), run it on the TOD server or use an approved SSH jump host. If you chose a private LAN address during setup, use that address from a permitted workstation.
4. On first use, compare the host fingerprint with the one shown in Settings before you accept it.

Ed25519, ECDSA and RSA keys of 2,048 bits or more are accepted. A key belongs to one user in one organization, with up to ten keys per user per organization.

### When it does not work

| What you see | What it means |
| --- | --- |
| "Local access only. Run on the TOD host or use an SSH jump host." | The terminal listens only on the server itself, which is the default. Run the command on the server, go through a jump host, or ask the system administrator to open it to your network. |
| "Terminal gateway unavailable." | The terminal service is not running or cannot be reached. |
| "Key already registered or ten-key limit reached." | Remove a key you no longer use, or use the one already registered. |
| The login is refused after it worked before | The key was revoked, or you are no longer a member of the organization. |

### Use it

Press **?** for the list of views. The keys used most:

| Key | View |
| --- | --- |
| **0**, **1**, **2** | Overview, devices, firing alerts |
| **/** | Find a device |
| **Enter** | Details of the selected device |
| **g**, **c** | Interface traffic, CPU and memory charts |
| **o** | [Stored logs and traps](logs-and-traps.md#read-stored-logs) |
| **x** | [Traffic flows](traffic-flows.md#in-the-terminal) |
| **r**, **t**, **Esc** | Reload, switch theme, go back |

Viewers read only. Operators and administrators can also acknowledge or silence a firing alert, and must confirm with an uppercase **Y**.

To remove a key, choose **Revoke** in **Settings → Terminal access**. New logins with it fail, and an open session loses access at its next request. What is already on the screen can stay there.

The full key list, the standalone gateway and the installation settings are in the [9.16 terminal guide](../9.16/terminal.md).

## Limits

| Limit | Value |
| --- | --- |
| Who | Operator role or above for SSH and WinBox on a device. No API key. |
| Remote WinBox | Ends after 10 minutes idle and after 2 hours, by default |
| Terminal keys | Ten per user per organization |
| Terminal scope | One organization per login |
