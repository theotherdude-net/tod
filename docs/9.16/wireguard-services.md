# Forward services over WireGuard

Use this when a device is behind a WireGuard peer and TOD needs to reach it directly. Each mapping uses one alias in the organization’s tunnel subnet. Two sites can use the same private device address with different aliases. Reserve each target individually.

## Choose access

1. As an organization administrator, open **VPN → Downstream monitoring** and select an enabled gateway. When adding a new RouterOS peer in **Add device**, you can also select **Add downstream devices** after its first handshake.
2. Choose only the services required. Enter a unique name and the device’s private IPv4 address, or select an imported Dude device. Choose **Reserve address**. This updates the tunnel configuration. It does not change the gateway firewall.
3. Expand the target and select **Review forwarding**. Check the WireGuard source, alias, destination and protocols before confirming. Existing mappings can be edited here.
4. Apply the rules using one of the methods below. Select **Test selected services**. For a new device, choose a polling credential before **Enroll and start polling**. Enrollment inherits the gateway site and upstream relationship. A port test alone cannot enroll a device.

| Service | Forward | What the wizard checks |
| --- | --- | --- |
| Ping | ICMP echo request | Reply from the alias |
| SNMP | UDP 161 | System object ID using a v2c community or a saved v2c or v3 credential profile |
| SSH and SFTP | TCP 22 | Port connectivity. For an enrolled RouterOS device with a pinned key and standard port, the saved SSH login and SFTP subsystem |
| RouterOS API over TLS | TCP 8729 | The poller checks API login with the selected RouterOS profile or the enrolled router’s compatible saved settings. Otherwise only the TCP port is tested |
| WinBox | TCP 8291 | Port connectivity. With SSH selected and sufficient read permission, TOD also checks the SSH account’s WinBox group policy |

The service list uses standard ports. Ping, SNMP and SSH forwarding work independently of the downstream vendor. Native API and WinBox options are for RouterOS. TOD does not enable a device service, grant account permissions, run a backup or open a WinBox session during these checks. Verify actual WinBox login with **Device details → Remote**. A separate SSH key account can have different permissions from the WinBox login.

## Apply forwarding

**Managed RouterOS 7 gateway.** Verify the gateway SSH host key in TOD first. The API must reach the saved gateway address over SSH. The account needs read access to the WireGuard interface and IP address and permission to write firewall rules. Select **Apply to RouterOS gateway**. TOD checks the enabled `wg-portal` interface and assigned address, replaces only rules tagged `tod-wg-<mapping UUID>` and checks the resulting rule counts. Each service gets a destination NAT rule, a source masquerade rule and a forward accept rule. Existing firewall order still matters. A drop earlier in the chain can block traffic. Review order locally.

**Manual setup or another gateway.** Select **Save for manual setup** and implement the displayed plan on the gateway. On the WireGuard interface, match the displayed source and destination alias, forward only the selected protocols to the private address, translate the source to the gateway LAN address and allow return traffic. RouterOS commands are available under the preview. Other platforms require their own firewall syntax. Keep the WAN closed. Saving the plan records the intended services only.

## Credentials and validation

Create profiles under **Settings → Device Credentials → Credential Profiles** in the same organization. An SNMP collection profile defines metrics and is separate from the credential. The remote agent’s local SNMPv3 secrets stay with the agent. For a direct SNMP test provide a TOD credential profile or v2c community. For native polling select a RouterOS profile. If both types are provided for enrollment, the RouterOS profile takes priority. Testing an existing device leaves its polling method and credentials intact.

A working tunnel alone does not verify forwarding. Check that both the API and poller route the tenant subnet through WireGuard. Allow the translated gateway LAN source on the downstream device. For WinBox check the service and the intended login’s group policy. For SSH verify the host key before using stored credentials. Treat a failed login, an unavailable test and an unreachable port separately.

## Change or remove access

Review the new selection and reapply to change managed rules. Replacement can briefly interrupt forwarding. On a command failure TOD attempts to restore the prior managed selection. If the connection drops or rollback cannot be confirmed, inspect the tagged rules on the gateway before retrying. The database and the router do not share a transaction.

Use **Remove mapping → Remove managed rules** to stop forwarding while retaining the reservation. Deleting an enrolled device through the administrator UI also cleans up its managed rules. A failed cleanup blocks that deletion. An API key cannot trigger managed cleanup. Remove managed rules in the UI first. Release the alias separately once the device is removed. Releasing a managed reservation also removes its rules.

Existing manual mappings start with ping and SNMP selected. Older `tod-monitor-<alias>` rules and hand-written rules stay under operator control. Check these for duplicate access when migrating. Disable superseded rules, verify new connections and remove obsolete manual rules before releasing an alias. Never reuse an alias that still has forwarding rules on the gateway.
