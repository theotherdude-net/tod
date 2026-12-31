"""Check effective port bindings without running containers or using real secrets."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INTERNAL = {"postgres": [5432], "redis": [6379], "nats": [4222, 8222], "openbao": [8200]}


@pytest.mark.parametrize("overlay", ["override", "prod", "staging"])
def test_compose_port_isolation(tmp_path, overlay):
    if (
        not shutil.which("docker")
        or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode
    ):
        pytest.skip("requires Docker Compose v2")

    # Render copies so a local .env or .env.prod is never read or logged.
    files = ["docker-compose.yml", f"docker-compose.{overlay}.yml"]
    command = ["docker", "compose", "-p", "tod-port-test"]
    for name in files:
        shutil.copyfile(ROOT / name, tmp_path / name)
        command += ["-f", name]
    for filename in (".env", ".env.prod", ".env.staging"):
        (tmp_path / filename).write_text(
            "BAO_UNSEAL_KEY=private-key\nOPENBAO_TOKEN=private-token\nJWT_SECRET_KEY=private-jwt\n"
        )
    env = {
        "DATABASE_URL": "postgresql+asyncpg://postgres:fixture@postgres:5432/tod",
        "TOD_SERVICE_DATABASE_URL": "postgresql+asyncpg://tod_service:fixture@postgres:5432/tod",
        "NATS_API_PASSWORD": "synthetic-api",
        "NATS_POLLER_PASSWORD": "synthetic-poller",
        "PATH": os.environ["PATH"],
        "HOME": str(Path.home()),
    }
    for name in (
        "STAGING_APP_PASSWORD",
        "STAGING_POLLER_PASSWORD",
        "WINBOX_WORKER_TOKEN",
        "JWT_SECRET_KEY",
        "POLLER_DATABASE_URL",
        "CREDENTIAL_ENCRYPTION_KEY",
        "BAO_UNSEAL_KEY",
        "OPENBAO_TOKEN",
    ):
        env[name] = "test-value"

    raw = subprocess.check_output(
        [*command, "config", "--format", "json"], env=env, cwd=tmp_path, text=True, timeout=30
    )
    services = json.loads(raw)["services"]
    api = services["api"]
    store = api["environment"]["GIT_STORE_PATH"]
    assert store == "/data/git-store"
    mounts = [m for m in api["volumes"] if m["target"] == store]
    folder = "staging-git-store" if overlay == "staging" else "git-store"
    assert len(mounts) == 1 and not mounts[0].get("read_only")
    assert Path(mounts[0]["source"]).resolve() == (tmp_path / "docker-data" / folder).resolve()
    assert services["api"]["environment"]["DATABASE_URL"] == env["TOD_SERVICE_DATABASE_URL"]
    assert services["api"]["environment"]["SYNC_DATABASE_URL"] == ""
    assert services["migrate"]["environment"]["DATABASE_URL"] == env["DATABASE_URL"]
    assert services["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    probe = services["nats-ready"]
    assert probe["image"] == services["redis"]["image"]
    assert probe["healthcheck"]["test"][0] == "CMD"
    assert probe["healthcheck"]["test"][-1].startswith("http://nats:8222/healthz")
    assert set(probe["depends_on"]) == {"nats"}
    for name in ("api", "poller"):
        assert services[name]["depends_on"]["nats-ready"]["condition"] == "service_healthy"
    for role in ("api", "poller"):
        service = services[role]
        environment = service["environment"]
        assert not environment.get("BAO_UNSEAL_KEY")
        assert not environment.get("OPENBAO_TOKEN")
        assert environment["OPENBAO_TOKEN_FILE"] == "/run/tod-transit/token"
        assert service["depends_on"]["openbao"]["condition"] == "service_healthy"
        expected = {("/run/tod-transit", "bao_" + role, True)}
        if role == "api":
            expected.add(("/run/tod-terminal", "terminal_runtime", False))
        assert {
            (v["target"], v["source"], v.get("read_only", False))
            for v in service["volumes"]
            if v["target"].startswith("/run/tod")
        } == expected
    terminal = services["terminal"]
    assert {
        (v["target"], v["source"], v.get("read_only", False))
        for v in terminal["volumes"]
        if v["target"].startswith("/run/tod")
    } == {("/run/tod-terminal", "terminal_runtime", False)}
    assert "JWT_SECRET_KEY" not in services["poller"]["environment"]
    bao = services["openbao"]
    assert "JWT_SECRET_KEY" not in bao["environment"]
    startup = {"/etc/openbao/config.hcl", "/init/init.sh"}
    assert {v["target"] for v in bao["volumes"] if v.get("read_only")} >= startup
    assert any(mount.startswith("/run/tod-startup:") for mount in bao["tmpfs"])
    prepare = "\n".join(bao["entrypoint"])
    assert prepare.index("cp /etc/openbao/config.hcl /init/init.sh") < prepare.index(
        "exec su-exec openbao"
    )
    bao_command = "\n".join(bao["command"])
    assert "bao server -config=/run/tod-startup/config.hcl" in bao_command
    assert "/bin/sh /run/tod-startup/init.sh" in bao_command
    if overlay == "prod":
        for source in ("scripts/init-postgres-prod.sql", "docker-data/postgres-init/init.sql"):
            if source.startswith("docker-data/"):
                env["TOD_INIT_SQL_PATH"] = "./" + source
                raw = subprocess.check_output(
                    [*command, "config", "--format", "json"],
                    env=env,
                    cwd=tmp_path,
                    text=True,
                    timeout=30,
                )
            mounts = json.loads(raw)["services"]["postgres"]["volumes"]
            init = [m for m in mounts if m["target"] == "/docker-entrypoint-initdb.d/init.sql"]
            assert len(init) == 1
            assert (
                init[0]["read_only"]
                and Path(init[0]["source"]).resolve() == (tmp_path / source).resolve()
            )

    for name, ports in INTERNAL.items():
        actual = [
            (port.get("host_ip"), int(port["published"]), port["target"])
            for port in services[name].get("ports", [])
        ]
        expected = [("127.0.0.1", p, p) for p in ports] if overlay == "override" else []
        assert sorted(actual) == expected, name

    # The overlay must not enable anything on a default installation.
    assert "collector" not in services
    assert not services["api"]["environment"].get("TOD_COLLECTOR")
    assert "NATS_COLLECTOR_PASSWORD" not in services["nats"]["environment"]
    extra = "docker-compose.collector.yml"
    shutil.copyfile(ROOT / extra, tmp_path / extra)
    cmd = [*command, "-f", extra, "--profile", "collector", "config", "--format", "json"]
    env.update(NATS_COLLECTOR_PASSWORD="synthetic-collector", COLLECTOR_IMAGE="fixture:poller")
    missing = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert missing.returncode and "COLLECTOR_HOST_IP" in missing.stderr
    env["COLLECTOR_HOST_IP"] = "192.0.2.7"
    cfg = json.loads(subprocess.check_output(cmd, cwd=tmp_path, env=env, text=True, timeout=30))
    active = cfg["services"]
    collector = active["collector"]
    assert collector["profiles"] == ["collector"]
    assert collector["user"] == "65534:65534" and collector["read_only"]
    assert collector["cap_drop"] == ["ALL"] and not collector.get("volumes")
    assert collector["mem_limit"] == "268435456"
    assert collector["command"] == ["collector"]
    assert set(collector["environment"]) == {
        "COLLECTOR_HOST_IP",
        "NATS_HOST",
        "NATS_COLLECTOR_PASSWORD",
    }
    assert set(collector["networks"]) == {"collector_bus"}
    # Docker discards all host mappings on an internal-only network.
    bus = cfg["networks"]["collector_bus"]
    assert bus["driver"] == "bridge" and not bus.get("internal")
    assert bus["driver_opts"]["com.docker.network.bridge.enable_ip_masquerade"] == "false"
    assert "tod" not in collector["networks"] and "tod" in active["nats"]["networks"]
    assert collector["pull_policy"] == "never"
    assert {name for name, s in active.items() if "collector_bus" in s.get("networks", {})} == {
        "nats",
        "collector",
    }
    assert active["api"]["environment"]["TOD_COLLECTOR"] == "1"
    assert active["nats"]["command"] == ["-c", "/etc/nats/collector.conf"]
    assert {"nats.conf", "collector.conf", "collector-grants.conf"} <= {
        Path(v["target"]).name for v in active["nats"]["volumes"] if v.get("read_only")
    }
    assert {
        name
        for name, s in active.items()
        if s.get("environment", {}).get("NATS_COLLECTOR_PASSWORD")
    } == {"nats", "collector"}
    assert {
        (p["host_ip"], int(p["published"]), p["target"], p["protocol"]) for p in collector["ports"]
    } == {
        ("192.0.2.7", host, internal, "udp")
        for host, internal in ((514, 5514), (162, 5162), (2055, 2055), (6343, 6343))
    }
    assert "collector_vpn" not in cfg["networks"]
    assert not active["wireguard"]["environment"].get("TOD_COLLECTOR")

    vpn = "docker-compose.collector-vpn.yml"
    shutil.copyfile(ROOT / vpn, tmp_path / vpn)
    rendered = subprocess.check_output(
        [*command, "-f", extra, "-f", vpn, "--profile", "collector", "config", "--format", "json"],
        cwd=tmp_path,
        env=env,
        text=True,
        timeout=30,
    )
    cfg = json.loads(rendered)
    linked = cfg["services"]
    assert cfg["networks"]["collector_vpn"]["internal"] is True
    assert {
        name for name, service in linked.items() if "collector_vpn" in service.get("networks", {})
    } == {"collector", "wireguard"}
    for name, base in (("collector", "collector_bus"), ("wireguard", "tod")):
        service = linked[name]
        assert set(service["networks"]) == {base, "collector_vpn"}
        assert service["networks"]["collector_vpn"]["interface_name"] == "todvpn0"
        assert service["ports"] == active[name]["ports"]
        assert service.get("cap_add") == active[name].get("cap_add")
    assert linked["collector"]["cap_drop"] == ["ALL"]
    assert linked["collector"]["environment"]["TOD_COLLECTOR_VPN"] == "1"
    assert linked["wireguard"]["environment"]["TOD_COLLECTOR"] == "1"
