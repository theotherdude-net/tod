"""Render the gateway's actual rules without invoking host network tools."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def routes(tmp_path, enabled, addresses):
    script = (ROOT / "infrastructure/dependencies/tod-wg").read_text()
    # Run only a private copy, including all /run outputs. The isolated PATH
    # contains text filters and stubs, never the host firewall or wg binary.
    local = tmp_path / "tod-wg"
    local.write_text(script.replace("/run/", str(tmp_path) + "/"))
    for tool in ("awk", "tr", "sort", "cat", "cut"):
        (tmp_path / tool).symlink_to(shutil.which(tool))
    for tool, body in {
        "wg": 'printf "%s\\n" "$PEERS"',
        "iptables": 'echo "$*" >>calls',
        "iptables-restore": "cat",
        "getent": 'echo getent >>calls; printf "%s\\n" "$ADDRESSES"',
    }.items():
        binary = tmp_path / tool
        binary.write_text("#!/bin/sh\n" + body + "\n")
        binary.chmod(0o700)
    return subprocess.check_output(
        ["/bin/sh", str(local), "--test-routes"],
        cwd=tmp_path,
        text=True,
        timeout=5,
        env={
            "PATH": str(tmp_path),
            "TOD_COLLECTOR": str(int(enabled)),
            "ADDRESSES": addresses,
            "PEERS": "peer1 10.10.1.3/32 10.10.1.254/32\npeer2 10.10.2.3/32 10.10.3.0/24 192.0.2.1/32",
        },
    ).splitlines()


@pytest.mark.parametrize(
    "enabled,addresses",
    [(False, "192.0.2.10"), (True, ""), (True, "bad"), (True, "192.0.2.1\n192.0.2.2")],
)
def test_vpn_collection_closed(tmp_path, enabled, addresses):
    lines = routes(tmp_path, enabled, addresses)
    assert not any("DNAT --to-destination" in s for s in lines)
    assert "-F TOD-COLLECT" in lines
    assert [s for s in lines if s.startswith("-A TOD-FWD")][-1] == "-A TOD-FWD -i wg0 -j DROP"
    assert ("getent" in (tmp_path / "calls").read_text()) == enabled
    assert len([s for s in lines if "-j SNAT" in s]) == 2


@pytest.mark.parametrize("address", ["192.0.2.9", "192.0.2.10"])
def test_vpn_collection_exact_peers(tmp_path, address):
    lines = routes(tmp_path, True, address + " collector")
    forwards = [s for s in lines if s.startswith("-A TOD-FWD")]
    assert forwards[-1] == "-A TOD-FWD -i wg0 -j DROP"
    assert "-A TOD-FWD -o todvpn0 -j DROP" in forwards
    # Both the peer and a reserved alias are assigned /32s. There must be
    # no rule for an unassigned host, a cross-tenant destination or a /24.
    expected = set()
    for tenant, host in [(1, 3), (1, 254), (2, 3)]:
        for published, port in [(514, 5514), (162, 5162), (2055, 2055), (6343, 6343)]:
            sender = f"10.10.{tenant}.{host}/32"
            gateway = f"10.10.{tenant}.1"
            expected.add(
                f"-A TOD-COLLECT -i wg0 -s {sender} -d {gateway} -p udp --dport {published} -j DNAT --to-destination {address}:{port}"
            )
            assert any(
                f"-i wg0 -o todvpn0 -s {sender} -d {address} -p udp --dport {port} " in line
                and f"--ctstate DNAT --ctorigdst {gateway} --ctorigdstport {published} -j ACCEPT"
                in line
                for line in forwards
            )
    assert {s for s in lines if s.startswith("-A TOD-COLLECT")} == expected
    assert len([s for s in forwards if "-i wg0 " in s and "-j ACCEPT" in s]) == 12
    assert any("--ctstate DNAT --ctdir ORIGINAL -j DROP" in s for s in forwards)
