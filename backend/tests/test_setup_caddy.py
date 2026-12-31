"""Caddy activation on an empty fixture host. No host binaries or services are touched."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "tod.example.org"
STOCK = "# Local welcome page\n:80 {\n    root * /usr/share/caddy\n    file_server\n}\n"
UNIT = "ActiveState=active\nExecStart={ argv[]=/usr/bin/caddy run --environ --config /etc/caddy/Caddyfile ; }\nExecReload={ argv[]=/usr/bin/caddy reload --config /etc/caddy/Caddyfile --force ; }\n"


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from scripts import setup_caddy as caddy

    spec = importlib.util.spec_from_file_location("caddy_fixture", ROOT / "setup.py")
    wizard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wizard)
    wizard.PROJECT_ROOT = tmp_path
    wizard.ENV_PROD = tmp_path / ".env.prod"
    wizard._detect_proxy = lambda kind, cfg: kind == "caddy"
    live = tmp_path / "Caddyfile"
    live.write_text(STOCK)
    tool = tmp_path / "tool"
    tool.touch(mode=0o755)
    monkeypatch.setattr(caddy, "LIVE", live)
    monkeypatch.setattr(caddy, "TOOLS", (tool,))
    monkeypatch.setattr(caddy, "OWNER", os.getuid())
    case = SimpleNamespace(
        wizard=wizard, lib=caddy, live=live, unit=UNIT, fail="", calls=[], reloads=0
    )

    def command(argv, **kwargs):
        assert kwargs.get("timeout", 0) > 0
        assert "shell" not in kwargs
        case.calls.append(argv)
        if argv[0] == "systemctl":
            assert argv[1] == "show" and "caddy.service" in argv
            return subprocess.CompletedProcess(argv, 0, case.unit)
        if argv[0] == "caddy":
            assert argv[1:] == ["validate", "--config", "-", "--adapter", "caddyfile"]
            case.validated = kwargs["input"]
            if case.fail == "validate":
                raise subprocess.CalledProcessError(1, argv, stderr="private marker")
            return subprocess.CompletedProcess(argv, 0)
        assert argv[:2] == ["sudo", "--"]
        action = Path(argv[2]).name
        assert argv[2] == "/usr/bin/" + action
        for arg in argv[3:]:
            if arg.startswith("/") and arg != "/dev/stdin":
                assert Path(arg).parent == tmp_path
        if action == "install":
            assert argv[3:6] == ["-m", "0644", "/dev/stdin"]
            Path(argv[-1]).write_bytes(kwargs["input"])
            if case.fail == "edited":
                live.write_text("operator changed this")
            if case.fail == "staged":
                Path(argv[-1]).write_text("unexpected")
        elif action == "cp":
            assert not Path(argv[-1]).exists()
            shutil.copy2(*argv[-2:])
        elif action == "mv":
            os.replace(*argv[-2:])
        elif action == "systemctl":
            assert argv[3:] == ["reload", "caddy.service"]
            case.reloads += 1
            if case.fail == "both" or (case.fail == "reload" and case.reloads == 1):
                raise subprocess.CalledProcessError(1, argv, stderr="private marker")
        elif action == "unlink":
            Path(argv[-1]).unlink()
        else:
            pytest.fail(action)
        return subprocess.CompletedProcess(argv, 0)

    case.run = command
    wizard._run_tool = command
    return case


@pytest.mark.parametrize(
    "value", ["", STOCK, "# Welcome\n", ":80 { root /usr/share/caddy file_server }"]
)
def test_stock_or_empty_only(host, value):
    host.live.write_text(value)
    assert host.lib.available(host.run)
    assert all(a[0] == "systemctl" for a in host.calls)


@pytest.mark.parametrize(
    "reason",
    [
        "site",
        "other",
        "extra",
        "symlink",
        "links",
        "writable",
        "inactive",
        "override",
        "large",
        "absent",
        "custom-unit",
        "unreadable",
    ],
)
def test_skip_non_stock_host_without_privileges(host, reason):
    if reason == "site":
        host.live.write_text("portal.example.org { respond 200 }")
    elif reason == "other":
        host.live.write_text(STOCK.replace("/usr/share/caddy", "/srv/other"))
    elif reason == "extra":
        host.live.write_text(STOCK + "import sites/*\n")
    elif reason == "symlink":
        host.live.symlink_to(host.live.rename(host.live.with_name("other")))
    elif reason == "links":
        host.live.with_name("other").hardlink_to(host.live)
    elif reason == "writable":
        host.live.chmod(0o666)
    elif reason == "inactive":
        host.unit = UNIT.replace("=active", "=inactive")
    elif reason == "override":
        host.unit = UNIT.replace("/etc/caddy/Caddyfile", "/custom/Caddyfile")
    elif reason == "large":
        host.live.write_text("#" + "x" * 65537)
    elif reason == "absent":
        host.live.unlink()
    elif reason == "custom-unit":
        host.unit = UNIT.replace("run --environ", "run --resume --environ")
    else:
        host.live.write_bytes(b"\xff\xfe")
    assert not host.lib.available(host.run)
    assert not any(a[0] == "sudo" for a in host.calls)


def test_install_validated_canonical_bytes_and_keep_original(host):
    before = host.lib.available(host.run)
    saved = host.lib.activate(host.run, DOMAIN, before)
    assert saved.read_text() == STOCK and saved.parent == host.live.parent
    assert host.live.read_bytes() == host.validated
    for item in [
        b"tod.example.org {",
        b"handle /api/*",
        b"127.0.0.1:8001",
        b"flush_interval -1",
        b"127.0.0.1:3000",
    ]:
        assert item in host.validated
    assert b"{$" not in host.validated and host.reloads == 1


@pytest.mark.parametrize(
    "bad",
    [
        "tod.example.org\nrespond 200",
        "site.test:80",
        "localhost",
        "*.example.org",
        "192.0.2.3",
        "a.example.org/",
    ],
)
def test_domain_must_be_canonical(host, bad):
    original = host.lib.available(host.run)
    with pytest.raises(host.lib.CaddyError):
        host.lib.activate(host.run, bad, original)
    assert not any(a[0] == "sudo" for a in host.calls)


@pytest.mark.parametrize("failure", ["before", "validate", "edited", "staged", "reload", "both"])
def test_reject_changes_and_restore_failed_reloads(host, failure):
    before = host.lib.available(host.run)
    host.fail = failure
    if failure == "before":
        host.live.write_text("operator changed this")
    with pytest.raises(host.lib.CaddyError) as error:
        host.lib.activate(host.run, DOMAIN, before)
    assert "private marker" not in str(error.value)
    assert host.live.read_text() == (
        "operator changed this" if failure in ("edited", "before") else STOCK
    )
    if failure == "both":
        assert "manually" in str(error.value)
    if failure in ("reload", "both"):
        assert host.reloads == 2
    if failure in ("before", "validate"):
        assert not any(a[0] == "sudo" for a in host.calls)
    assert not list(host.live.parent.glob("*.tmp"))


def choose(monkeypatch, *values):
    answers = iter(values)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))


def site():
    return dict(
        interactive=True,
        review_proxy=True,
        domain=DOMAIN,
        app_base_url="https://" + DOMAIN,
        admin_email="admin@example.org",
    )


@pytest.mark.parametrize("skip", ["existing", "unattended", "custom", "decline", "nginx"])
def test_activation_is_an_explicit_fresh_interactive_choice(host, monkeypatch, skip):
    setup = host.wizard
    config = site()
    flags = []
    entries = ["y", "1"]
    if skip == "existing":
        setup.ENV_PROD.touch()
    elif skip == "unattended":
        flags = ["--non-interactive", "--proxy", "caddy", "--yes"]
        config["interactive"] = False
        entries = []
    elif skip == "custom":
        host.live.write_text("import sites/*")
    elif skip == "decline":
        entries.append("")
    else:
        entries[-1] = "2"
    choose(monkeypatch, *entries)
    setup.wizard_reverse_proxy(config, setup._build_parser().parse_args(flags))
    assert not config.get("caddy_setup")
    assert not any(a[0] == "sudo" for a in host.calls)
    assert config["proxy_choice"] == ("nginx" if skip == "nginx" else "caddy")


def test_editing_the_site_clears_earlier_approval(host, monkeypatch):
    config = site()
    args = host.wizard._build_parser().parse_args([])
    choose(monkeypatch, "y", "1", "y", "n")
    host.wizard.wizard_reverse_proxy(config, args)
    assert config["caddy_setup"] and host.live.read_text() == STOCK
    host.wizard.wizard_reverse_proxy(config, args)
    assert not config.get("caddy_setup") and not config.get("proxy_choice")


def test_approved_setup_never_installs_an_edited_draft(host, monkeypatch, capsys):
    setup = host.wizard
    config = site()
    choose(monkeypatch, "y", "1", "y", "n")
    setup.wizard_reverse_proxy(config, setup._build_parser().parse_args([]))
    assert config["caddy_setup"]
    setup.save_proxy_draft(config, "caddy")
    Path(config["proxy_path"]).write_text("private marker")
    setup.test_configured_https = MagicMock(side_effect=AssertionError)
    setup.first_sign_in(config)
    setup.test_configured_https.assert_not_called()
    assert host.live.read_bytes() == host.validated and host.reloads == 1
    out = capsys.readouterr().out
    assert "private marker" not in out
    assert "certificate" in out and "sudo" in out and "Caddyfile" in out
    assert "HTTPS is ready" not in out
