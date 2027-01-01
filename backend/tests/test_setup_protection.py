"""Check the installer without network access or real container ownership changes."""

import errno
import importlib.util
import json
import re
import socket
import stat
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest


@pytest.fixture
def wizard(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[2] / "setup.py"
    spec = importlib.util.spec_from_file_location("setup_protection", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(module, "ENV_PROD", tmp_path / ".env.prod")
    monkeypatch.setattr(module, "INIT_SQL_PROD", tmp_path / module.INIT_SQL_RELATIVE)
    return module


@pytest.mark.parametrize(
    "version,ok",
    [
        ("Docker Compose version v2.10.0", False),
        ("Docker Compose version v2.16.2", False),
        ("Docker Compose version 2.17.0", True),
        ("Docker Compose version v2.40.3-desktop.1", True),
        ("Docker Compose version v5.0.1", True),
        ("Docker Compose version unknown", False),
        ("", False),
    ],
)
def test_dependency_restart_requires_compose_217(wizard, monkeypatch, capsys, version, ok):
    docker = wizard.subprocess.CompletedProcess
    command = MagicMock(side_effect=[docker([], 0), docker([], 0, stdout=version)])
    monkeypatch.setattr(wizard, "_run_tool", command)
    assert wizard.check_docker() is ok
    assert [c.args[0] for c in command.call_args_list] == [
        ["docker", "info"],
        ["docker", "compose", "version"],
    ]
    if not ok:
        assert "2.17" in capsys.readouterr().out


@pytest.mark.parametrize("problem", ["timeout", "absent"])
def test_compose_failure_stops_setup(wizard, monkeypatch, capsys, problem):
    result = wizard.subprocess.CompletedProcess
    failure = (
        wizard.subprocess.TimeoutExpired("docker", 10) if problem == "timeout" else result([], 1)
    )
    monkeypatch.setattr(wizard, "_run_tool", MagicMock(side_effect=[result([], 0), failure]))
    assert not wizard.check_docker()
    assert "2.17" in capsys.readouterr().out


def test_preflight_uses_transports_and_reports_udp_conflicts(wizard, monkeypatch):
    factory = MagicMock()
    probe = factory.return_value.__enter__.return_value
    probe.bind.side_effect = [None, None, OSError(errno.EADDRINUSE, "in use")]
    monkeypatch.setattr(socket, "socket", factory)
    monkeypatch.setattr(wizard, "warn", MagicMock())
    wizard.check_ports()
    assert factory.call_args_list == [
        call(socket.AF_INET, socket.SOCK_STREAM),
        call(socket.AF_INET, socket.SOCK_STREAM),
        call(socket.AF_INET, socket.SOCK_DGRAM),
    ]
    probe.bind.assert_called_with(("0.0.0.0", 51820))
    wizard.warn.assert_called_once_with("Port 51820 (WireGuard (UDP)) is already in use")


def test_sql_installation_private_parent_and_container_readability(wizard, tmp_path):
    sql = wizard.INIT_SQL_PROD
    sql.parent.mkdir(parents=True)
    sql.parent.chmod(0o755)
    target = tmp_path / "original"
    target.write_text("untouched")
    sql.symlink_to(target)
    wizard.write_init_sql_prod(
        dict(app_user_password="fake", poller_user_password="demo", postgres_db="tod")
    )
    assert target.read_text() == "untouched"
    assert stat.S_IMODE(sql.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(sql.stat().st_mode) == 0o644
    assert "CREATE ROLE app_user" in sql.read_text()
    assert list(sql.parent.iterdir()) == [sql]


def test_wireguard_permissions_are_directory_only(wizard, monkeypatch, tmp_path):
    shared = tmp_path / "docker-data/wireguard/wg_confs"
    shared.mkdir(parents=True)
    private = shared / "wg0.conf"
    private.touch(mode=0o600)
    chown = MagicMock()
    monkeypatch.setattr(wizard.os, "chown", chown)
    # macOS filesystems can discard setgid on directories. Assert the exact
    # request as well as effective access bits on the filesystem under test.
    chmod = MagicMock(side_effect=wizard.os.chmod)
    monkeypatch.setattr(wizard.os, "chmod", chmod)
    wizard.prepare_data_dirs()
    assert any(c.args[:2] == (shared, 0o2770) for c in chmod.call_args_list)
    chown.assert_any_call(shared, 1000, 1001)
    chown.assert_any_call(shared.parent, 1000, 1001)
    assert stat.S_IMODE(shared.parent.stat().st_mode) == 0o710
    assert stat.S_IMODE(shared.stat().st_mode) & 0o777 == 0o770
    assert stat.S_IMODE(private.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "proxy,suffix,directive",
    [
        ("apache", ".conf", "ServerName demo.example.org"),
        ("nginx", ".conf", "server_name demo.example.org;"),
        ("traefik", ".yaml", 'rule: "Host(`demo.example.org`)"'),
        (
            "haproxy",
            ".cfg",
            "acl tod_host hdr(host) -i demo.example.org demo.example.org:443 demo.example.org:80",
        ),
        ("caddy", ".caddy", "demo.example.org {"),
    ],
)
def test_proxy_drafts_are_private_and_noninteractive(wizard, proxy, suffix, directive, capsys):
    args = wizard._build_parser().parse_args(
        [
            "--non-interactive",
            "--domain",
            "demo.example.org",
            "--proxy",
            proxy,
            "--generate-postgres-password",
        ]
    )
    config = {}
    wizard.wizard_database(config, args)
    wizard.wizard_admin(config, args)
    wizard.wizard_domain(config, args)
    wizard.wizard_reverse_proxy(config, args)
    draft = Path(config["proxy_path"])
    assert draft.parent == wizard.PROJECT_ROOT / "proxy-drafts"
    assert draft.suffix == suffix
    assert stat.S_IMODE(draft.stat().st_mode) == 0o600
    content = draft.read_text()
    assert "YOUR_TOD_HOST" not in content and "tod.example.com" not in content
    assert directive in {line.strip() for line in content.splitlines()}
    assert re.search(r"(?<![\w.])127\.0\.0\.1\}?:8001\b", content)
    wizard.wizard_reverse_proxy(config, args)
    assert Path(config["proxy_path"]) != draft and draft.read_text() == content
    text = capsys.readouterr().out
    for key in ["postgres_password", "app_user_password", "poller_user_password", "admin_password"]:
        assert config[key][:8] not in text
        assert config[key][:8] not in wizard.mask_secret(config[key])


def test_unattended_setup_checks_domain_and_existing_installation(wizard):
    args = wizard._build_parser().parse_args(
        [
            "--non-interactive",
            "--generate-postgres-password",
            "--domain",
            "bad host",
            "--proxy",
            "nginx",
        ]
    )
    with pytest.raises(SystemExit):
        wizard.wizard_domain({}, args)
    with pytest.raises(SystemExit):
        wizard.wizard_reverse_proxy({"app_base_url": "http://demo.example.org"}, args)
    wizard.ENV_PROD = wizard.PROJECT_ROOT / ".env.prod"
    wizard.ENV_PROD.touch()
    with pytest.raises(SystemExit):
        wizard.wizard_database({}, args)


def test_health_timeout_is_not_success(wizard, monkeypatch, capsys):
    clock = MagicMock()
    clock.time.side_effect = [0, 61]
    monkeypatch.setattr(wizard, "time", clock)
    assert wizard.health_check({}) is False
    output = capsys.readouterr().out
    assert "Setup Complete" not in output
    assert "logs winbox-worker" in output


def test_unattended_lan_address_needs_no_https_proxy(wizard):
    args = wizard._build_parser().parse_args(
        [
            "--non-interactive",
            "--no-https",
            "--domain",
            "192.0.2.1:3000",
        ]
    )
    config = {}
    wizard.wizard_domain(config, args)
    wizard.wizard_reverse_proxy(config, args)
    assert config["app_base_url"] == "http://192.0.2.1:3000"
    assert not config["proxy_configured"]


def test_diagnostics_require_consent_and_never_send_exception_text(wizard, monkeypatch):
    connection = MagicMock()
    monkeypatch.setattr(wizard.http.client, "HTTPSConnection", connection)
    sender = wizard.SetupTelemetry()
    sender.step("wizard", "failure", error_message="sensitive text")
    connection.assert_not_called()
    monkeypatch.setattr(wizard, "_TELEMETRY_TOKEN", "synthetic")
    monkeypatch.setattr(wizard, "_collect_environment", lambda: {})
    monkeypatch.setattr(wizard, "_get_app_version", lambda: ("test", "test"))
    connection.return_value.getresponse.return_value.__enter__.return_value.status = 204
    sender.enable()
    sender.step("wizard", "failure", error_message="sensitive text", error_code="ValueError")
    connection.assert_called_once_with("telemetry.theotherdude.net", timeout=10)
    request = connection.return_value.request.call_args
    assert request.args == ("POST", "/api/v1/ingest")
    assert request.kwargs["headers"]["Authorization"] == "Bearer synthetic"
    body = request.kwargs["body"]
    assert b"sensitive text" not in body and b"ValueError" in body


@pytest.mark.parametrize("reply", ["", "n", "y", None])
def test_only_explicit_consent_starts_diagnostics(wizard, monkeypatch, reply):
    args = wizard._build_parser().parse_args([] if reply is not None else ["--non-interactive"])
    prompt = MagicMock(return_value=reply)
    monkeypatch.setattr("builtins.input", prompt)
    collect = MagicMock(return_value={})
    monkeypatch.setattr(wizard, "_collect_environment", collect)
    connection = MagicMock()
    connection.return_value.getresponse.return_value.__enter__.return_value.status = 204
    monkeypatch.setattr(wizard.http.client, "HTTPSConnection", connection)
    reporter = wizard.SetupTelemetry()
    config = {}
    wizard.wizard_telemetry(config, reporter, args)
    reporter.step("wizard", "success")
    assert prompt.call_count == int(reply is not None)
    assert config["telemetry_enabled"] is (reply == "y")
    if reply == "y":
        collect.assert_called_once_with()
        connection.assert_called_once_with("telemetry.theotherdude.net", timeout=10)
        assert connection.return_value.request.call_args.args == ("POST", "/api/v1/ingest")
    else:
        collect.assert_not_called()
        connection.assert_not_called()


@pytest.mark.parametrize("checkout", ["archive", "worktree", "clone"])
def test_diagnostics_report_packaged_release(wizard, tmp_path, monkeypatch, checkout):
    (tmp_path / "VERSION").write_text("10.0.0\n")
    (tmp_path / "RELEASE").write_text("10.0.0-rc.4\n")
    if checkout == "worktree":
        (tmp_path / ".git").write_text("gitdir: test\n")
    elif checkout == "clone":
        (tmp_path / ".git").mkdir()

    def git(argv, **kwargs):
        assert kwargs["cwd"] == tmp_path
        value = "v9.15.4-529-g123abcd" if "describe" in argv else "123abcd"
        return wizard.subprocess.CompletedProcess(argv, 0, value)

    runner = MagicMock(side_effect=git)
    monkeypatch.setattr(wizard, "_run_tool", runner)
    monkeypatch.setattr(wizard, "_collect_environment", lambda: {"os": "Linux"})
    request = MagicMock()
    request.return_value.getresponse.return_value.__enter__.return_value.status = 204
    monkeypatch.setattr(wizard.http.client, "HTTPSConnection", request)
    reporter = wizard.SetupTelemetry()
    wizard.wizard_telemetry(
        {}, reporter, wizard._build_parser().parse_args(["--non-interactive", "--telemetry"])
    )
    reporter.step("wizard", "success")
    event = json.loads(request.return_value.request.call_args.kwargs["body"])["events"][0]
    assert event["app_version"] == "10.0.0-rc.4"
    assert event["build_id"] == ("unknown" if checkout == "archive" else "123abcd")
    if checkout == "archive":
        runner.assert_not_called()


def test_diagnostics_ignore_unrecognized_version_text(wizard, tmp_path):
    (tmp_path / "RELEASE").write_text("local note\n")
    (tmp_path / "VERSION").write_text("10.0.0\n")
    assert wizard._get_app_version() == ("10.0.0", "unknown")
    (tmp_path / "VERSION").write_text("local note\n")
    assert wizard._get_app_version() == ("unknown", "unknown")


@pytest.mark.parametrize("extra", [[], ["--non-interactive", "--telemetry"]])
def test_explicit_opt_out_prevents_diagnostics(wizard, monkeypatch, extra):
    args = wizard._build_parser().parse_args(["--no-telemetry", *extra])
    prompt = MagicMock(return_value=True)
    monkeypatch.setattr(wizard, "ask_yes_no", prompt)
    sender = MagicMock()
    config = {}
    wizard.wizard_telemetry(config, sender, args)
    prompt.assert_not_called()
    sender.enable.assert_not_called()
    assert not config["telemetry_enabled"]


def test_installer_rejects_symlink_before_chown(wizard, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    path = wizard.PROJECT_ROOT / wizard.API_WRITABLE_DIRS[0]
    path.parent.mkdir(exist_ok=True, parents=True)
    path.symlink_to(outside, target_is_directory=True)
    chown = MagicMock()
    monkeypatch.setattr(wizard.os, "chown", chown)
    with pytest.raises(PermissionError):
        wizard.prepare_data_dirs()
    chown.assert_not_called()


@pytest.mark.parametrize(
    "profile,limit", [(None, "512M"), ("compact", "512M"), ("standard", "1G"), ("large", "2G")]
)
def test_database_profile(wizard, profile, limit):
    flags = ["--non-interactive", "--generate-postgres-password"]
    if profile:
        flags.extend(["--database-profile", profile])
    config = {}
    wizard.wizard_database(config, wizard._build_parser().parse_args(flags))
    assert config["postgres_memory_limit"] == limit


@pytest.mark.parametrize(
    "answer,limit", [("", "512M"), ("compact", "512M"), ("Standard", "1G"), (" LARGE ", "2G")]
)
def test_database_choices_before_input(wizard, monkeypatch, capsys, answer, limit):
    def select(prompt):
        assert "Database profile [compact]" in prompt
        screen = capsys.readouterr().out
        assert "PostgreSQL container memory limit" in screen
        lines = [" ".join(line.split()).lower() for line in screen.splitlines()]
        for name, size, use in (
            ("compact", "512 mib", "small"),
            ("standard", "1 gib", "frequent polling"),
            ("large", "2 gib", "queries"),
        ):
            rows = [line for line in lines if line.startswith(name + " ")]
            assert len(rows) == 1, f"Expected one row for {name} before input"
            assert size in rows[0] and use in rows[0]
            assert len(rows[0]) < 72
        assert "enter" in screen.lower()
        return answer

    monkeypatch.setattr("builtins.input", select)
    assert wizard.database_memory(wizard._build_parser().parse_args([])) == limit


def test_database_menu_only_for_interactive_selection(wizard, monkeypatch, capsys):
    parser = wizard._build_parser()
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected prompt"))
    assert wizard.database_memory(parser.parse_args(["--non-interactive"])) == "512M"
    assert wizard.database_memory(parser.parse_args(["--database-profile", "standard"])) == "1G"
    wizard.ENV_PROD.write_text("POSTGRES_MEMORY_LIMIT=1536M\n")
    assert wizard.database_memory(parser.parse_args([])) == "1536M"
    assert "PostgreSQL container memory limit" not in capsys.readouterr().out
    assert wizard.DATABASE_PROFILES == {"compact": "512M", "standard": "1G", "large": "2G"}


def test_database_prompt_and_rerun(wizard, monkeypatch):
    parser = wizard._build_parser()
    answers = iter(["invalid", "Standard"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert wizard.database_memory(parser.parse_args([])) == "1G"
    wizard.ENV_PROD.write_text('POSTGRES_MEMORY_LIMIT="1536M" # custom\n')
    assert wizard.database_memory(parser.parse_args(["--non-interactive"])) == "1536M"
    assert wizard.database_memory(parser.parse_args(["--database-profile", "large"])) == "2G"
    wizard.ENV_PROD.write_text("POSTGRES_MEMORY_LIMIT=invalid\n")
    with pytest.raises(SystemExit):
        wizard.database_memory(parser.parse_args([]))
    with pytest.raises(SystemExit):
        parser.parse_args(["--database-profile", "invalid"])


@pytest.mark.parametrize("init", ["", "./docker-data/postgres-init/init.sql"])
def test_clean_restore_bind_sources(wizard, tmp_path, monkeypatch, init):
    monkeypatch.setattr(wizard.os, "chown", MagicMock(side_effect=AssertionError))
    wizard.prepare_restore_dirs(init)
    sql = tmp_path / (init or "scripts/init-postgres-prod.sql")
    assert sql.read_text().startswith("--")
    assert stat.S_IMODE(sql.stat().st_mode) == 0o644
    for d in [*wizard.API_WRITABLE_DIRS, *wizard.WIREGUARD_MODES]:
        assert (tmp_path / d).is_dir()
    assert (tmp_path / "docker-data/wireguard/custom-cont-init.d/10-forwarding.sh").is_file()
    sql.write_text("-- existing init")
    wizard.prepare_restore_dirs(init)
    assert sql.read_text() == "-- existing init"


def test_restore_requires_regular_init_source(wizard, tmp_path):
    sql = wizard.INIT_SQL_PROD
    sql.mkdir(parents=True)
    with pytest.raises(FileNotFoundError):
        wizard.prepare_restore_dirs(wizard.INIT_SQL_RELATIVE)
    sql.rmdir()
    sql.symlink_to(tmp_path / "other")
    with pytest.raises(PermissionError):
        wizard.prepare_restore_dirs(wizard.INIT_SQL_RELATIVE)
    with pytest.raises(FileNotFoundError):
        wizard.prepare_restore_dirs("custom-init.sql")
    assert not (tmp_path / "custom-init.sql").exists()


def test_wireguard_installer_denies_other_ingress(wizard, tmp_path):
    folder = tmp_path / "docker-data/wireguard/custom-cont-init.d"
    folder.mkdir(parents=True)
    wizard.write_forwarding_script()
    script = (folder / "10-forwarding.sh").read_text()
    assert "-A FORWARD -i wg0 -o eth0 -j DROP" in script
    assert "-A FORWARD -i wg0 -o wg0 -j DROP" in script
    assert "iptables -A FORWARD -i wg0 -j DROP" in script
    assert "TOD-COLLECT" not in script and "DNAT" not in script
