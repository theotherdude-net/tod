"""Installer paths with synthetic configuration and no live sockets or services."""

import errno
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOST = "192.0.2.7"
GRANTS = Path("docker-data/collector/collector-grants.conf")
BASE = ["docker-compose.yml", "docker-compose.prod.yml"]
OVERLAY = "docker-compose.collector.yml"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("collector_setup", ROOT / "setup.py")
    wizard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wizard)
    monkeypatch.chdir(tmp_path)
    wizard.PROJECT_ROOT = tmp_path
    wizard.ENV_PROD = tmp_path / ".env.prod"
    for name in (*BASE, "docker-compose.build.yml", OVERLAY):
        shutil.copyfile(ROOT / name, name)
    starter = Path("infrastructure/helm/files/collector-grants.conf")
    starter.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / starter, starter)
    for key in (
        "COLLECTOR_IMAGE",
        "COLLECTOR_HOST_IP",
        "NATS_COLLECTOR_PASSWORD",
        "COLLECTOR_GRANTS_FILE",
        "TOD_VERSION",
        "TOD_COLLECTOR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(wizard.socket, "socket", MagicMock())
    monkeypatch.setattr(sys, "argv", ["setup.py", "--collector"])
    return wizard


def answer(monkeypatch, *values):
    prompt = MagicMock(side_effect=values)
    monkeypatch.setattr("builtins.input", prompt)
    return prompt


@pytest.mark.parametrize("values", [("",), ("n",), (EOFError(),), ()])
def test_new_install_defaults_off(setup, monkeypatch, values):
    prompt = answer(monkeypatch, *values)
    args = setup._build_parser().parse_args([] if values else ["--non-interactive"])
    config = {}
    setup.wizard_collector(config, args)
    assert not config.get("collector_ip")
    assert prompt.call_count == len(values)
    assert not setup.socket.socket.called
    assert not Path(".env.collector").exists()
    assert not GRANTS.exists()


def test_new_install_explicit_choice(setup, monkeypatch, capsys):
    prompt = answer(monkeypatch, "y", "0.0.0.0", "2001:db8::1", "invalid", HOST)
    config = {}
    setup.wizard_collector(config, setup._build_parser().parse_args([]))
    assert config["collector_ip"] == HOST
    assert prompt.call_count == 5
    assert "syslog" in prompt.call_args_list[0].args[0].lower()
    text = capsys.readouterr().out
    assert all(str(p) in text for p in (514, 162, 2055, 6343))
    assert not Path(".env.collector").exists()
    assert not GRANTS.exists()


def test_collector_only_no_installation_or_mixed_flags(setup, monkeypatch):
    monkeypatch.setattr(setup, "_run_tool", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(setup, "preflight", MagicMock(side_effect=AssertionError))
    assert setup.main() == 1
    assert not setup.ENV_PROD.exists()
    monkeypatch.setattr(sys, "argv", ["setup.py", "--collector", "--yes"])
    with pytest.raises(SystemExit) as exc:
        setup.main()
    assert exc.value.code == 2


def write_production(env):
    keys = (
        "NATS_API_PASSWORD",
        "NATS_POLLER_PASSWORD",
        "DATABASE_URL",
        "TOD_SERVICE_DATABASE_URL",
        "POLLER_DATABASE_URL",
        "CREDENTIAL_ENCRYPTION_KEY",
        "WINBOX_WORKER_TOKEN",
        "JWT_SECRET_KEY",
        "BAO_UNSEAL_KEY",
        "OPENBAO_TOKEN",
    )
    env.write_text("TOD_VERSION=10.0.0-test\n" + "".join(f"{k}=fixture\n" for k in keys))


@pytest.fixture
def existing(setup, monkeypatch):
    write_production(setup.ENV_PROD)
    monkeypatch.setattr(setup, "preflight", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(setup, "wizard_telemetry", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(setup, "write_env_prod", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(setup, "bootstrap_openbao", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(setup, "prepare_data_dirs", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(setup, "_run_tool", MagicMock(side_effect=AssertionError))
    setup.collector_services = MagicMock(return_value={"api", "nats", "nats-ready", "poller"})
    setup.run_compose = MagicMock(
        return_value=subprocess.CompletedProcess([], 0, "api\nnats\nnats-ready\ncollector\n")
    )
    return setup


def test_add_only_cancel_is_side_effect_free(existing, monkeypatch, capsys):
    answer(monkeypatch, HOST, "")
    before = existing.ENV_PROD.read_bytes()
    assert existing.main() == 0
    text = capsys.readouterr().out
    for item in (HOST, "API", "NATS", "514", "162", "2055", "6343"):
        assert item in text
    assert existing.ENV_PROD.read_bytes() == before
    assert not Path(".env.collector").exists() and not GRANTS.exists()
    assert not existing.run_compose.called


def test_add_only_targets_only_collector_services(existing, monkeypatch, capsys):
    before = existing.ENV_PROD.read_bytes()
    answer(monkeypatch, HOST, "y")
    assert existing.main() == 0
    private = Path(".env.collector")
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert stat.S_IMODE(GRANTS.parent.stat().st_mode) == 0o700
    assert (
        GRANTS.read_bytes()
        == (ROOT / "infrastructure/helm/files/collector-grants.conf").read_bytes()
    )
    assert existing.ENV_PROD.read_bytes() == before
    assert list(Path.cwd().glob(".env.prod*")) == [existing.ENV_PROD]
    settings = dict(line.split("=", 1) for line in private.read_text().splitlines())
    assert settings["COLLECTOR_HOST_IP"] == HOST
    password = settings["NATS_COLLECTOR_PASSWORD"]
    output = capsys.readouterr().out
    assert (
        len(password) >= 32 and password not in output and "NATS_COLLECTOR_PASSWORD" not in output
    )
    assert "Logs, traps and flows" in output and "permissions" in output
    calls = existing.run_compose.call_args_list
    (up,) = (c for c in calls if c.args[0] == "up")
    assert up.kwargs["collector"] and up.kwargs["capture"]
    assert {"--no-deps", "--no-build", "--pull", "never", "--wait"} <= set(up.args)
    assert set(up.args[-4:]) == {"api", "nats", "nats-ready", "collector"}
    assert not any(c.args[0] in {"down", "build", "pull", "restart", "rm"} for c in calls)
    before = private.read_bytes()
    GRANTS.write_text("# assigned\n")
    existing.run_compose.reset_mock()
    existing.collector_services.return_value.add("collector")
    answer(monkeypatch)
    assert existing.main() == 0
    assert not existing.run_compose.called
    assert private.read_bytes() == before and GRANTS.read_text() == "# assigned\n"


def test_private_retry_after_interrupted_start(existing, monkeypatch, capsys):
    answer(monkeypatch, HOST, "y")
    existing.run_compose.side_effect = subprocess.CalledProcessError(1, ["private-detail"])
    assert existing.main() == 1
    sidecar = Path(".env.collector")
    before = sidecar.read_bytes()
    out = capsys.readouterr().out
    assert "private-detail" not in out and "setup.py --collector" in out
    GRANTS.write_text("# retained\n")
    existing.run_compose.side_effect = None
    answer(monkeypatch, "y")
    assert existing.main() == 0
    assert sidecar.read_bytes() == before and GRANTS.read_text() == "# retained\n"


@pytest.mark.parametrize("path", [".env.collector", "docker-data", str(GRANTS)])
def test_no_follow_or_takeover(existing, monkeypatch, path):
    target = Path("untouched")
    target.write_text("unmanaged")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).symlink_to(target.resolve())
    answer(monkeypatch, HOST, "y")
    assert existing.main() == 1
    assert target.read_text() == "unmanaged"
    assert not existing.run_compose.called


@pytest.mark.parametrize(
    "how", ["shell", "unmanaged", "insecure-file", "shared", "busy", "nonlocal"]
)
def test_refuse_conflicting_settings(existing, monkeypatch, how):
    if how == "shell":
        monkeypatch.setenv("COLLECTOR_HOST_IP", "0.0.0.0")
    elif how == "unmanaged":
        existing.collector_services.return_value.add("collector")
    elif how == "insecure-file":
        Path(".env.collector").write_text("COLLECTOR_HOST_IP=0.0.0.0\n")
        Path(".env.collector").chmod(0o644)
    elif how == "shared":
        with existing.ENV_PROD.open("a") as f:
            f.write("NATS_COLLECTOR_PASSWORD=fixture\n")
    else:
        err = errno.EADDRINUSE if how == "busy" else errno.EADDRNOTAVAIL
        existing.socket.socket.return_value.__enter__.return_value.bind.side_effect = OSError(
            err, "test"
        )
    before = existing.ENV_PROD.read_bytes()
    answer(monkeypatch, HOST, "y")
    assert existing.main() == 1
    assert not existing.run_compose.called
    assert existing.ENV_PROD.read_bytes() == before
    assert not GRANTS.exists()


@pytest.mark.parametrize("source", [False, True])
def test_real_compose_maps_only_selected_address(setup, source):
    if (
        not shutil.which("docker")
        or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode
    ):
        pytest.skip("requires Docker Compose v2")
    write_production(setup.ENV_PROD)
    if source:
        setup.COMPOSE_CMD.extend(["-f", "docker-compose.build.yml"])
    setup.prepare_collector(HOST)

    def render(enabled):
        result = setup.run_compose("config", "--format", "json", collector=enabled, capture=True)
        return json.loads(result.stdout)["services"]

    base, active = render(False), render(True)
    assert "collector" not in base
    assert not base["api"]["environment"].get("TOD_COLLECTOR")
    assert "NATS_COLLECTOR_PASSWORD" not in base["nats"]["environment"]
    assert active["api"]["environment"]["TOD_COLLECTOR"] == "1"
    collector = active["collector"]
    assert active["poller"]["image"] == collector["image"]
    assert collector["image"].endswith(":10.0.0-test")
    assert collector["pull_policy"] == "never"
    assert {
        (p["host_ip"], int(p["published"]), p["target"], p["protocol"]) for p in collector["ports"]
    } == {
        (HOST, host, port, "udp")
        for host, port in ((514, 5514), (162, 5162), (2055, 2055), (6343, 6343))
    }
    assert {
        s for s, c in active.items() if c.get("environment", {}).get("NATS_COLLECTOR_PASSWORD")
    } == {"nats", "collector"}
    assert any(
        m["target"] == "/etc/nats/collector-grants.conf"
        and m["read_only"]
        and m["source"] == str(GRANTS.resolve())
        for m in active["nats"]["volumes"]
    )
    assert "collector_vpn" not in collector["networks"]


@pytest.mark.parametrize(
    "case", ["base", "source", "different", "custom", "manual", "stale", "offline"]
)
def test_running_stack_guard(setup, case):
    names = ["api", "nats", "nats-ready", "poller"]
    files = BASE.copy()
    if case == "source":
        files.append("docker-compose.build.yml")
    elif case == "custom":
        files.append("extra.yml")
    elif case == "manual":
        files.append(OVERLAY)
    folder = Path.cwd() if case != "different" else Path.cwd() / "other"
    paths = ",".join(str(folder / f) for f in files)

    def compose(*args, **kwargs):
        assert kwargs["capture"]
        if args[0] == "ps":
            status = "running" if case != "offline" else "exited"
            out = "\n".join(f"{name} {status} container-{name}" for name in names)
        else:
            assert args[0] == "config"
            out = json.dumps({"services": {name: {"image": f"fixture/{name}"} for name in names}})
        return subprocess.CompletedProcess([], 0, out)

    def inspect(cmd, **kwargs):
        assert kwargs["capture_output"]
        if cmd[:3] == ["docker", "image", "inspect"]:
            out = "\n".join("local-" + v.split("/")[1] for v in cmd if v.startswith("fixture/"))
        else:
            assert cmd[:2] == ["docker", "inspect"]
            prefix = "stale" if case == "stale" else "local"
            out = "\n".join(f"{prefix}-{v[10:]} {paths}" for v in cmd if v.startswith("container-"))
        return subprocess.CompletedProcess([], 0, out)

    setup.run_compose = compose
    setup._run_tool = inspect
    if case in ("base", "source"):
        assert setup.collector_services(False) == set(names)
    else:
        with pytest.raises(setup.CollectorError):
            setup.collector_services(False)


@pytest.mark.parametrize("address", [None, HOST])
def test_fresh_wizard_launches_the_requested_stack(setup, monkeypatch, address):
    monkeypatch.setattr(
        sys,
        "argv",
        ["setup.py", "--non-interactive", "--yes"]
        + (["--collector-ip", address] if address else []),
    )
    for name in (
        "preflight",
        "wizard_build_mode",
        "wizard_database",
        "wizard_security",
        "wizard_admin",
        "wizard_email",
        "wizard_domain",
        "wizard_terminal",
        "wizard_reverse_proxy",
        "wizard_telemetry",
        "prepare_data_dirs",
        "write_init_sql_prod",
        "bootstrap_openbao",
        "pull_images",
        "health_check",
    ):
        monkeypatch.setattr(setup, name, MagicMock(return_value=True))
    monkeypatch.setattr(setup, "SetupTelemetry", MagicMock())
    monkeypatch.setattr(setup.signal, "signal", MagicMock())
    monkeypatch.setattr(setup, "_read_version", lambda: "10.0.0-test")
    monkeypatch.setattr(
        setup, "_run_tool", MagicMock(return_value=subprocess.CompletedProcess([], 0))
    )
    monkeypatch.setattr(setup, "show_summary", MagicMock(return_value=True))
    monkeypatch.setattr(setup, "write_env_prod", lambda config: write_production(setup.ENV_PROD))
    setup.run_compose = MagicMock(
        return_value=subprocess.CompletedProcess([], 0, "api\nnats\ncollector\nnats-ready\n")
    )
    assert setup.main() == 0
    assert setup.show_summary.call_args.args[0].get("collector_ip") == address
    assert setup.health_check.call_args.args[0].get("collector_ip") == address
    assert Path(".env.collector").exists() == bool(address)
    (up,) = (c for c in setup.run_compose.call_args_list if c.args[0] == "up")
    assert up.kwargs.get("collector", False) == bool(address)
    assert "--no-deps" not in up.args


def test_unattended_address_must_be_explicit_and_fresh(setup, monkeypatch):
    args = setup._build_parser().parse_args(["--non-interactive", "--collector-ip", "0.0.0.0"])
    with pytest.raises(SystemExit):
        setup.wizard_collector({}, args)
    write_production(setup.ENV_PROD)
    monkeypatch.setattr(setup, "preflight", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(sys, "argv", ["setup.py", "--non-interactive", "--collector-ip", HOST])
    with pytest.raises(SystemExit) as exc:
        setup.main()
    assert exc.value.code == 2
    assert not Path(".env.collector").exists()


def test_existing_wizard_offers_safe_shortcut(existing, monkeypatch):

    answer(monkeypatch, "4")
    assert existing.check_existing_env(existing._build_parser().parse_args([])) == "collector"


def test_fresh_install_decline_creates_no_collector_files(setup, monkeypatch):
    answer(monkeypatch, "n")
    config = {}
    setup.wizard_collector(config, setup._build_parser().parse_args([]))
    setup.run_compose = MagicMock()
    assert setup.start_stack(config.get("collector_ip"))
    assert setup.run_compose.call_count == 1
    assert not setup.run_compose.call_args.kwargs.get("collector")
    assert not Path(".env.collector").exists() and not GRANTS.exists()


def test_missing_collector_is_not_a_success(setup, capsys):
    setup.run_compose = MagicMock(return_value=subprocess.CompletedProcess([], 0, ""))
    assert not setup.health_check({"collector_ip": HOST})
    assert "Setup Complete" not in capsys.readouterr().out


def test_no_active_approval_if_overlay_was_removed(setup):
    names = ("api", "nats", "nats-ready", "poller", "collector")
    services = {name: {"image": "fixture"} for name in names}
    paths = ",".join(str(Path.cwd() / name) for name in BASE)

    def result(out):
        return subprocess.CompletedProcess([], 0, out)

    setup.run_compose = MagicMock(
        side_effect=[
            result("\n".join(f"{k} running id-{k}" for k in names)),
            result(json.dumps({"services": services})),
        ]
    )
    setup._run_tool = MagicMock(
        side_effect=[
            result("image\n" * len(names)),
            result("\n".join(f"image {paths}" for _ in names)),
        ]
    )
    assert "api" not in setup.collector_services(True)
