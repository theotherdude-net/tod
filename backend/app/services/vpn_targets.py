"""Map individual private addresses through a tenant WireGuard peer."""

from ipaddress import IPv4Address, IPv4Network
import asyncio
import re
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from app.models.device import Device
from app.models.vpn import VpnPeer
from app.services import device_ssh, vpn_service
from app.services.backup_service import _backup_credentials, _ssh_client_keys

REVERSE = {"logs": "udp dst-port=514,162", "flows": "udp dst-port=2055,6343"}

SERVICES = {
    **REVERSE,
    "ping": "icmp icmp-options=8:0",
    "snmp": "udp dst-port=161",
    "ssh": "tcp dst-port=22",
    "routeros": "tcp dst-port=8729",
    "winbox": "tcp dst-port=8291",
}

PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def validate_target(address):
    ip = IPv4Address(address)
    if not any(ip in subnet for subnet in PRIVATE) or ip in IPv4Network("10.10.0.0/16"):
        raise ValueError("Choose a private LAN address outside TOD's tunnel range")
    return str(ip)


def allocate(subnet, used):
    network = IPv4Network(subnet)
    if network.prefixlen != 24 or not network.subnet_of(IPv4Network("10.10.0.0/16")):
        raise ValueError("Invalid VPN subnet")
    for ip in reversed(list(network.hosts())[1:]):
        if str(ip) not in used:
            return str(ip)
    raise ValueError("No free monitoring addresses")


def commands(
    subnet, alias, address, interface="wg-portal", *, services=("ping", "snmp"), target_id=None
):
    """RouterOS v7. Only explicit telemetry selections allow device-initiated UDP."""
    network = IPv4Network(subnet)
    alias = IPv4Address(alias)
    if (
        alias not in network
        or alias in (network[0], network[1], network[-1])
        or not network.subnet_of(IPv4Network("10.10.0.0/16"))
        or network.prefixlen != 24
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", interface)
    ):
        raise ValueError("Invalid monitoring interface or address")
    ip = validate_target(address)
    tag = f"tod-wg-{UUID(str(target_id))}" if target_id else f"tod-monitor-{alias}"
    remove = [
        f'/ip firewall {table} remove [find where comment="{tag}"]' for table in ("filter", "nat")
    ]
    rules = []
    for service in services:
        protocol = SERVICES[service]
        if service in REVERSE:
            match = f"src-address={ip} dst-address={network[1]} out-interface={interface} protocol={protocol}"
            rules.extend(
                (
                    f'/ip firewall filter add chain=forward {match} action=accept comment="{tag}"',
                    f'/ip firewall nat add chain=srcnat {match} action=src-nat to-addresses={alias} comment="{tag}"',
                )
            )
            continue
        match = f"src-address={network[1]} protocol={protocol}"
        for table, body in (
            (
                "nat",
                f"chain=dstnat in-interface={interface} dst-address={alias} action=dst-nat to-addresses={ip}",
            ),
            ("nat", f"chain=srcnat dst-address={ip} action=masquerade"),
            (
                "filter",
                f"chain=forward in-interface={interface} dst-address={ip} connection-nat-state=dstnat action=accept",
            ),
        ):
            rules.append(f'/ip firewall {table} add {body} {match} comment="{tag}"')
    return {"apply": remove + rules, "remove": remove, "source": str(network[1])}


def plan(config, row, services):
    return commands(
        config.subnet, row["alias"], row["address"], services=services, target_id=row["id"]
    )


@asynccontextmanager
async def pinned_ssh(db, tenant, device):
    from app.services.device import require_allowed_address

    if not device or device.tenant_id != tenant or device.device_type != "routeros":
        raise HTTPException(409, "Automatic setup requires a managed RouterOS gateway.")
    if not device.ssh_host_key_fingerprint or device.ssh_host_key_changed_at:
        raise HTTPException(409, "Verify the SSH host key in Device details first.")
    await require_allowed_address(db, tenant, device.ip_address)
    creds = await _backup_credentials(db, device)
    async with device_ssh.connect(
        str(device.id),
        device.ip_address,
        port=device.ssh_port or 22,
        username=creds["username"],
        password=creds.get("password") or None,
        client_keys=_ssh_client_keys(creds.get("private_key")),
        agent_path=None,
        config=None,
        preferred_auth=("publickey", "password"),
        connect_timeout=6,
    ) as conn:
        yield conn, creds["username"]


async def execute(conn, command):
    result = await conn.run(command, timeout=5)
    if result.exit_status or result.stderr.strip():
        raise ValueError("RouterOS command failed")
    return result.stdout.strip()


async def install(conn, row, script, services):
    for cmd in script:
        if await execute(conn, cmd):
            raise ValueError("RouterOS rejected a firewall change")
    # Reverse services translate only the source. Existing forward access
    # still needs one destination rule and one masquerade per selection.
    nat_count = sum(1 if name in REVERSE else 2 for name in services)
    for table, expected in (("filter", len(services)), ("nat", nat_count)):
        query = (
            f'/ip firewall {table} print count-only where comment="tod-wg-{UUID(str(row["id"]))}"'
        )
        if await execute(conn, query) != str(expected):
            raise ValueError("Rule count mismatch")


async def deploy(db, config, peer, row, services):
    """Only run server-generated rules against this peer's pinned gateway."""
    gateway = await db.scalar(
        select(Device).where(Device.id == peer.device_id, Device.tenant_id == config.tenant_id)
    )
    old = row["services"] if row["managed"] else []
    try:
        async with pinned_ssh(db, config.tenant_id, gateway) as (conn, _):
            if (
                await execute(
                    conn,
                    '/interface wireguard print count-only where name="wg-portal" and disabled=no',
                )
                != "1"
            ):
                raise HTTPException(
                    409, "Expected an enabled wg-portal interface. Use manual setup."
                )
            if (
                await execute(
                    conn,
                    f'/ip address print count-only where interface=wg-portal and address="{peer.assigned_ip}"',
                )
                != "1"
            ):
                raise HTTPException(409, "The gateway address does not match this WireGuard peer.")
            try:
                await install(conn, row, plan(config, row, services)["apply"], services)
            except Exception:
                try:
                    await install(conn, row, plan(config, row, old)["apply"], old)
                except Exception:
                    raise HTTPException(
                        502,
                        "Could not confirm rollback. Inspect the tagged gateway rules before retrying.",
                    ) from None
                raise HTTPException(
                    502, "Gateway rejected the rules. Previous managed selection restored."
                ) from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            502, "Check gateway SSH reachability, host key and firewall write permission."
        ) from None
    await db.execute(
        text(
            "UPDATE vpn_targets SET managed=:m, services=:s WHERE tenant_id=:t AND peer_id=:p AND id=:id"
        ),
        dict(
            m=bool(services),
            s=services or [name for name in row["services"] if name not in REVERSE],
            t=config.tenant_id,
            p=peer.id,
            id=row["id"],
        ),
    )


async def cleanup_device(db, tenant, device_id, user):
    row = (
        (
            await db.execute(
                text(
                    "SELECT * FROM vpn_targets WHERE tenant_id=:t AND device_id=:d AND managed FOR UPDATE"
                ),
                dict(t=tenant, d=device_id),
            )
        )
        .mappings()
        .first()
    )
    if not row:
        return
    if user.is_api_key:
        raise HTTPException(
            409, "An administrator must remove managed gateway rules before API deletion."
        )
    peer = await db.scalar(
        select(VpnPeer).where(VpnPeer.id == row["peer_id"], VpnPeer.tenant_id == tenant)
    )
    config = await vpn_service.get_vpn_config(db, tenant)
    await deploy(db, config, peer, row, [])


async def tcp_check(address, port):
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), 3)
        writer.close()
        return "TCP reachable · login unverified"
    except OSError:
        return "No TCP connection"


async def ping_check(address):
    try:
        process = await asyncio.create_subprocess_exec(
            "ping",
            "-c",
            "1",
            "-W",
            "2",
            str(IPv4Address(address)),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            return await asyncio.wait_for(process.wait(), 4) == 0
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    except OSError:
        return None


async def check_ssh(db, tenant, target, checks):
    try:
        async with asyncio.timeout(12):
            async with pinned_ssh(db, tenant, target) as (conn, username):
                checks["ssh"] = "SSH authenticated · SFTP unverified"
                if "winbox" in checks and re.fullmatch(r"[A-Za-z0-9_.@-]+", username):
                    group = await execute(
                        conn, f':put [/user get [find where name="{username}"] group]'
                    )
                    if re.fullmatch(r"[A-Za-z0-9_.-]+", group):
                        policy = await execute(
                            conn, f':put [/user group get [find where name="{group}"] policy]'
                        )
                        if policy and "failure" not in policy:
                            allowed = "winbox" in re.split("[,; ]+", policy)
                            checks["winbox"] += (
                                " · SSH account has WinBox permission"
                                if allowed
                                else " · SSH account lacks WinBox permission"
                            )
                async with conn.start_sftp_client():
                    checks["ssh"] = "SSH and SFTP authenticated"
    except Exception:
        # Keep transport and authentication results distinct, including an untrusted key.
        if "TCP reachable" in checks["ssh"]:
            checks["ssh"] = "TCP reachable · check SSH host key and credentials"
