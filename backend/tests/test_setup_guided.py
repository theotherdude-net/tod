"""Exercise the installation prompts against disposable paths without contacting Docker."""

import importlib.util
import signal
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[2]
MAIL = "admin@example.org"
DOMAIN = "tod.example.org"


@pytest.fixture
def wizard(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("guided", ROOT / "setup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.real_health = mod.health_check
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setattr(mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(mod, "ENV_PROD", tmp_path / ".env.prod")
    monkeypatch.setattr(mod, "_detect_proxy", lambda name, cfg: False)
    monkeypatch.setattr(signal, "signal", MagicMock())
    monkeypatch.setattr(sys, "argv", ["setup.py"])
    monkeypatch.setattr(
        mod.getpass, "getpass", MagicMock(side_effect=AssertionError("no secret prompt"))
    )
    for fn in (
        "check_ram",
        "check_ports",
        "check_python_version",
        "check_docker",
        "write_env_prod",
        "write_init_sql_prod",
        "prepare_data_dirs",
        "bootstrap_openbao",
        "build_images",
        "pull_images",
        "start_stack",
        "health_check",
    ):
        monkeypatch.setattr(mod, fn, MagicMock(return_value=True))
    monkeypatch.setattr(
        mod, "_run_tool", MagicMock(return_value=mod.subprocess.CompletedProcess([], 0, ""))
    )
    monkeypatch.setattr(mod, "SetupTelemetry", MagicMock())
    (tmp_path / "RELEASE").write_text("10.0.0-rc.4\n")
    (tmp_path / "VERSION").write_text("10.0.0\n")
    return mod


def choose(monkeypatch, *entries):
    given = iter(entries)
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        try:
            value = next(given)
        except StopIteration:
            pytest.fail(f"Unexpected question {prompt}")
        if value is None:
            raise EOFError
        return value

    monkeypatch.setattr("builtins.input", answer)
    return prompts


@pytest.mark.parametrize("release,mode", [("10.0.0-rc.4", "source"), ("10.0.0", "prebuilt")])
def test_recommended_defaults(wizard, monkeypatch, capsys, release, mode):
    (wizard.PROJECT_ROOT / "RELEASE").write_text(release)
    prompts = choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "")
    assert wizard.main() == 0
    config = wizard.write_env_prod.call_args.args[0]
    assert config["admin_email"] == MAIL and config["admin_password_generated"]
    assert config["app_base_url"] == "https://" + DOMAIN
    assert config["postgres_memory_limit"] == "512M" and config["build_mode"] == mode
    assert not config["telemetry_enabled"] and not config["smtp_configured"]
    assert (config["ssh_bind"], config["ssh_port"]) == ("127.0.0.1", 2222)
    assert not config.get("collector_ip") and not config["proxy_configured"]
    assert len(prompts) == 6
    out = capsys.readouterr().out
    assert all(
        s in out
        for s in [
            "Recommended",
            "Customize",
            "compact",
            "standard",
            "large",
            "System email",
            "Edit",
        ]
    )
    assert "HTTPS encrypts the connection" in out
    assert "You don’t need a certificate for your domain yet." in out
    assert "Caddy can request one when you activate the site." in out
    assert "text dashboard" in out and "only from the TOD server" in out
    assert "keep the terminal local" not in out
    assert "-rc." not in out
    for key in (
        "postgres_password",
        "app_user_password",
        "admin_password",
        "jwt_secret",
        "encryption_key",
    ):
        assert config[key] and config[key][:8] not in out
    wizard.SetupTelemetry.return_value.enable.assert_not_called()
    assert all(call.args[0][0] == "docker" for call in wizard._run_tool.call_args_list)


def test_http_is_a_lab_choice_without_a_proxy_draft(wizard, monkeypatch, capsys):
    prompts = choose(monkeypatch, DOMAIN, "n")
    args = wizard.argparse.Namespace(non_interactive=False)
    config = {}
    wizard.wizard_domain(config, args)
    wizard.wizard_reverse_proxy(config, args)
    assert config["app_base_url"] == config["cors_origins"] == "http://" + DOMAIN
    assert not config["proxy_configured"]
    assert "Use HTTPS?" in prompts[-1] and "[Y/n]" in prompts[-1]
    output = capsys.readouterr().out
    assert "isolated lab" in output and "unencrypted" in output


@pytest.mark.parametrize("last", ["q", None])
def test_rejecting_an_install_leaves_no_draft(wizard, monkeypatch, last):
    choose(monkeypatch, "X", "1", MAIL, DOMAIN, "y", "2", "", last)
    assert wizard.main() == 1
    assert not (wizard.PROJECT_ROOT / "proxy-drafts").exists()
    wizard.write_env_prod.assert_not_called()
    wizard.start_stack.assert_not_called()


def test_corrections_change_only_the_selected_setting(wizard, monkeypatch):
    wizard.generate_admin_password = MagicMock(return_value="fixture-not-a-password")
    choose(
        monkeypatch,
        "",
        MAIL,
        DOMAIN,
        "y",
        "2",
        "y",
        "192.0.2.8",
        "e",
        "1",
        "standard",
        "e",
        "2",
        "invalid",
        "other@example.org",
        "e",
        "3",
        "new.example.org",
        "y",
        "3",
        "e",
        "4",
        "n",
        "e",
        "7",
        "2",
        "e",
        "7",
        "1",
        "",
    )
    assert wizard.main() == 0
    config = wizard.write_env_prod.call_args.args[0]
    assert not config.get("collector_ip")
    assert config["admin_email"] == "other@example.org"
    assert config["postgres_memory_limit"] == "1G"
    assert config["app_base_url"] == "https://new.example.org" and config["proxy_type"] == "Apache"
    drafts = list((wizard.PROJECT_ROOT / "proxy-drafts").iterdir())
    assert len(drafts) == 1
    names = [
        line.split()
        for line in drafts[0].read_text().splitlines()
        if line.strip().startswith("ServerName ")
    ]
    assert names == [["ServerName", "new.example.org"]] * 2
    assert wizard.COMPOSE_BUILD_OVERRIDE not in wizard.COMPOSE_CMD
    wizard.generate_admin_password.assert_called_once()
    wizard.pull_images.assert_called_once()
    wizard.build_images.assert_not_called()


def test_custom_can_change_email_terminal_and_choose_later(wizard, monkeypatch, capsys):
    raw = "synthetic-value-only"
    wizard.getpass.getpass.side_effect = [raw, ""]
    choose(
        monkeypatch,
        "2",
        "n",
        "2",
        "large",
        MAIL,
        "n",
        DOMAIN,
        "y",
        "",
        "",
        "y",
        "1",
        "n",
        "e",
        "5",
        "y",
        "smtp.example.org",
        "587",
        "",
        "mail@example.org",
        "y",
        "e",
        "6",
        "192.0.2.20",  # TEST-NET is correctly rejected as a terminal bind.
        "",
        "2233",
        "e",
        "7",
        "2",
        "",
    )
    assert wizard.main() == 0
    config = wizard.write_env_prod.call_args.args[0]
    assert config["postgres_password"] == raw and config["admin_password_generated"]
    assert config["postgres_memory_limit"] == "2G"
    assert config["smtp_configured"] and config["smtp_host"] == "smtp.example.org"
    assert (config["ssh_bind"], config["ssh_port"]) == ("127.0.0.1", 2233)
    output = capsys.readouterr().out
    assert "private LAN IPv4" in output
    assert "127.0.0.1" in output and "text dashboard" in output
    assert "browser access" in output and "this SSH session" in output
    assert "You don’t need a certificate for your domain yet." in output
    assert "Caddy can request one when you activate the site." in output
    assert config["proxy_type"] == "Caddy"
    assert wizard.COMPOSE_CMD.count(wizard.COMPOSE_BUILD_OVERRIDE) == 1
    assert raw not in output


@pytest.mark.parametrize(
    "version,stage",
    [
        ("10.0.0-rc.4", "build_images"),
        ("10.0.0", "pull_images"),
        ("10.0.0", "bootstrap_openbao"),
    ],
)
def test_retry_stage_keeps_reviewed_settings(wizard, monkeypatch, version, stage):
    (wizard.PROJECT_ROOT / "RELEASE").write_text(version)
    prompts = choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "", "y")
    operation = getattr(wizard, stage)
    operation.side_effect = [False, True]
    assert wizard.main() == 0
    assert "Retry" in prompts[-1] and len(prompts) == 7
    assert operation.call_count == 2
    wizard.write_env_prod.assert_called_once()
    wizard.write_init_sql_prod.assert_called_once()
    if stage != "bootstrap_openbao":
        wizard.bootstrap_openbao.assert_called_once()
    wizard.start_stack.assert_called_once()
    wizard.health_check.assert_called_once()


@pytest.mark.parametrize("source,reply", [(True, ""), (False, None)])
def test_stopped_image_stage_has_matching_recovery(wizard, monkeypatch, capsys, source, reply):
    (wizard.PROJECT_ROOT / "RELEASE").write_text("10.0.0-rc.4" if source else "10.0.0")
    choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "", reply)
    operation = wizard.build_images if source else wizard.pull_images
    operation.return_value = False
    assert wizard.main() == 1
    operation.assert_called_once()
    wizard.start_stack.assert_not_called()
    wizard.health_check.assert_not_called()
    wizard.write_env_prod.assert_called_once()
    out = capsys.readouterr().out
    assert "re-run setup.py" not in out and "replace settings" in out
    assert "Check services" in out
    cmd = "docker compose -f docker-compose.yml -f docker-compose.prod.yml"
    if source:
        cmd += " -f docker-compose.build.yml"
    else:
        assert "docker-compose.build.yml" not in out
    cmd += " --env-file .env.prod"
    action = "build" if source else "pull"
    assert f"{cmd} --parallel 1 {action} api poller frontend winbox-worker terminal" in out
    assert f"{cmd} up -d" in out
    assert wizard.write_env_prod.call_args.args[0]["postgres_password"] not in out


def test_unattended_failure_never_retries_or_suggests_start_before_bootstrap(
    wizard, monkeypatch, capsys
):
    choose(monkeypatch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "setup.py",
            "--non-interactive",
            "--yes",
            "--domain",
            DOMAIN,
            "--generate-postgres-password",
            "--no-telemetry",
        ],
    )
    wizard.bootstrap_openbao.return_value = False
    assert wizard.main() == 1
    wizard.bootstrap_openbao.assert_called_once()
    wizard.write_env_prod.assert_called_once()
    wizard.build_images.assert_not_called()
    wizard.start_stack.assert_not_called()
    out = capsys.readouterr().out
    assert "retry setup" not in out and "Keep .env.prod" in out
    assert " up -d" not in out


@pytest.mark.parametrize("reply,success", [("y", True), ("n", False)])
def test_retry_only_the_missing_dependency(wizard, monkeypatch, reply, success):
    choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "", reply)
    result = wizard.subprocess.CompletedProcess

    def inspect(argv, **kwargs):
        assert argv[:3] == ["docker", "image", "inspect"]
        return result(argv, int(argv[-1].startswith("tod-local/redis:")))

    wizard._run_tool.side_effect = inspect
    build = MagicMock(side_effect=[wizard.subprocess.TimeoutExpired("build", 1), None])
    monkeypatch.setattr(wizard, "run_compose", build)
    assert wizard.main() == (0 if success else 1)
    assert [c.args for c in build.call_args_list] == [("build", "redis")] * (1 + success)
    wizard.write_env_prod.assert_called_once()
    assert wizard.bootstrap_openbao.call_count == int(success)
    assert wizard._run_tool.call_count == (5 if success else 2)


def test_unattended_setup_does_not_enter_review_or_contact_site(wizard, monkeypatch):
    choose(monkeypatch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "setup.py",
            "--non-interactive",
            "--yes",
            "--domain",
            DOMAIN,
            "--generate-postgres-password",
            "--no-telemetry",
            "--proxy",
            "nginx",
            "--database-profile",
            "large",
        ],
    )
    assert wizard.main() == 0
    config = wizard.write_env_prod.call_args.args[0]
    assert config["postgres_memory_limit"] == "2G" and Path(config["proxy_path"]).is_file()
    assert all(call.args[0][0] == "docker" for call in wizard._run_tool.call_args_list)


def installed(wizard, extra=""):
    wizard.ENV_PROD.write_text(
        f"FIRST_ADMIN_PASSWORD=private-fixture\nAPP_BASE_URL=https://{DOMAIN}\nTOD_VERSION=10.0.0\n"
        + extra
    )
    wizard.ENV_PROD.chmod(0o600)
    return wizard.ENV_PROD.read_bytes()


@pytest.mark.parametrize("choice", ["", "3", "1", "4"])
def test_maintenance_does_not_reconfigure_or_dial(wizard, monkeypatch, choice, capsys):
    original = installed(wizard)
    wizard.add_collector = MagicMock(return_value=0)
    probe = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(wizard, "test_configured_https", probe)
    choose(monkeypatch, choice)
    assert wizard.main() == (0 if choice in ("1", "4") else 1)
    wizard.write_env_prod.assert_not_called()
    wizard.check_ports.assert_not_called()
    assert wizard.health_check.call_count == (1 if choice == "1" else 0)
    assert wizard.add_collector.call_count == (1 if choice == "4" else 0)
    assert wizard.ENV_PROD.read_bytes() == original
    assert not list(wizard.PROJECT_ROOT.glob(".env.prod.backup.*"))
    assert "private-fixture" not in capsys.readouterr().out
    probe.assert_not_called()


@pytest.mark.parametrize(
    "extra",
    [
        "",
        "APP_BASE_URL=https://other.example.org\n",
        "export APP_BASE_URL=https://other.example.org\n",
    ],
)
def test_existing_test_uses_only_the_configured_origin_without_docker(
    wizard, monkeypatch, capsys, extra
):
    from backend.app import https_check
    from unittest.mock import AsyncMock

    original = installed(wizard, extra)
    spy = AsyncMock(
        return_value={
            "url": "https://" + DOMAIN,
            "status": "ready",
            "expires": "2029-12-12T07:00:00+00:00",
        }
    )
    monkeypatch.setattr(https_check, "test_url", spy)
    choose(monkeypatch, "2")
    assert wizard.main() == (1 if extra else 0)
    if extra:
        spy.assert_not_called()
    else:
        spy.assert_awaited_once_with("https://" + DOMAIN, "10.0.0")
    wizard.check_docker.assert_not_called()
    wizard.write_env_prod.assert_not_called()
    assert not list(wizard.PROJECT_ROOT.glob(".env.prod.backup.*"))
    assert wizard.ENV_PROD.read_bytes() == original
    output = capsys.readouterr().out
    assert "private-fixture" not in output
    if not extra:
        assert "2029-12-12" in output and "HTTPS is ready" in output


@pytest.mark.parametrize(
    "bad",
    [
        "http://tod.example.org",
        "https://user@example.org",
        "https://tod.example.org:8443",
        "$(echo rejected)",
        "https://tod.example.org/admin",
    ],
)
def test_unconfigured_maintenance_cannot_trigger_a_test(wizard, monkeypatch, bad, capsys):
    from backend.app import https_check

    wizard.ENV_PROD.write_text("APP_BASE_URL=" + bad + "\n")
    wizard.ENV_PROD.chmod(0o600)
    probe = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(https_check, "test_url", probe)
    choose(monkeypatch, "2")
    assert wizard.main() == 1
    probe.assert_not_called()
    assert bad not in capsys.readouterr().out


def test_managed_collector_can_be_checked_but_never_overwritten(wizard, monkeypatch):
    original = installed(wizard)
    settings = wizard.PROJECT_ROOT / wizard.COLLECTOR_ENV
    settings.write_text("private-fixture")
    wizard._saved_collector_ip = MagicMock(return_value="192.0.2.4")
    choose(monkeypatch, "1")
    assert wizard.main() == 0
    assert wizard.health_check.call_args.args[0]["collector_ip"] == "192.0.2.4"
    choose(monkeypatch, "5")
    assert wizard.main() == 1
    wizard.write_env_prod.assert_not_called()
    assert wizard.ENV_PROD.read_bytes() == original and settings.read_text() == "private-fixture"
    assert not list(wizard.PROJECT_ROOT.glob(".env.prod.backup.*"))


def test_explicit_replacement_is_backed_up_only_after_final_confirmation(wizard, monkeypatch):
    original = installed(wizard)
    wizard.getpass.getpass.side_effect = ["synthetic-only", "", "synthetic-only", ""]

    def inputs(end):
        choose(
            monkeypatch, "5", "y", "n", "2", "compact", MAIL, "n", DOMAIN, "", "", "", "n", "n", end
        )

    inputs("q")
    assert wizard.main() == 1
    assert not list(wizard.PROJECT_ROOT.glob(".env.prod.backup.*"))
    inputs("")
    assert wizard.main() == 0
    (backup,) = wizard.PROJECT_ROOT.glob(".env.prod.backup.*")
    assert backup.read_bytes() == original and backup.stat().st_mode & 0o777 == 0o600
    wizard.write_env_prod.assert_called_once()


def test_service_check_is_distinct_from_new_install_and_secret_key(wizard, monkeypatch, capsys):
    wizard._run_tool.return_value = wizard.subprocess.CompletedProcess([], 0, "healthy")
    assert wizard.real_health({"maintenance": True})
    status = capsys.readouterr().out
    assert "running" in status and "Secret Key" not in status and "Setup Complete" not in status
    assert wizard.real_health(
        {"admin_email": MAIL, "app_base_url": "https://" + DOMAIN, "admin_password_generated": True}
    )
    text = capsys.readouterr().out
    for line in (
        "FIRST_ADMIN_PASSWORD",
        "First time signing in, or no Secret Key?",
        "Create my Secret Key",
        "I Have Saved My Emergency Kit",
        "Settings",
        "System email",
    ):
        assert line in text
    assert "stop sharing" not in text.lower()


def test_no_https_call_on_failed_services_unattended_or_declined(wizard, monkeypatch):
    wizard.test_configured_https = MagicMock(side_effect=AssertionError)
    wizard.health_check.return_value = False
    choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "")
    assert wizard.main() == 1
    wizard.health_check = wizard.real_health
    wizard._run_tool.return_value = wizard.subprocess.CompletedProcess([], 0, "healthy")
    choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "", "n")
    assert wizard.main() == 0
    choose(monkeypatch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "setup.py",
            "--non-interactive",
            "--yes",
            "--domain",
            DOMAIN,
            "--generate-postgres-password",
        ],
    )
    assert wizard.main() == 0
    wizard.test_configured_https.assert_not_called()


def test_fresh_explicit_test_and_followup_when_proxy_is_not_ready(wizard, monkeypatch, capsys):
    wizard.test_configured_https = MagicMock(return_value=False)
    wizard.health_check = wizard.real_health
    wizard._run_tool.return_value = wizard.subprocess.CompletedProcess([], 0, "healthy")
    choose(monkeypatch, "", MAIL, DOMAIN, "n", "n", "", "y")
    assert wizard.main() == 0
    wizard.test_configured_https.assert_called_once()
    text = capsys.readouterr().out
    assert "Test HTTPS" in text and "python3 setup.py" in text
    assert "HTTPS is ready" not in text


@pytest.mark.parametrize("condition", ["exposed", "symlink", "hardlink", "oversized", "empty"])
def test_refuse_ambiguous_environment_without_a_probe(wizard, monkeypatch, condition):
    installed(wizard)
    settings = wizard.ENV_PROD
    if condition == "exposed":
        settings.chmod(0o644)
    elif condition == "symlink":
        settings.symlink_to(settings.rename(settings.with_name("saved")))
    elif condition == "hardlink":
        settings.with_name("link").hardlink_to(settings)
    elif condition == "oversized":
        installed(wizard, "#" + "x" * 524288)
    else:
        settings.write_text("")
    wizard.test_configured_https = MagicMock(side_effect=AssertionError)
    choose(monkeypatch, "2")
    assert wizard.main() == 1
    wizard.test_configured_https.assert_not_called()
