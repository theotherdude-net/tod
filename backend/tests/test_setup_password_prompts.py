"""Only the installer password prompt reads hidden input."""

import getpass
import importlib.util
import warnings
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def wizard(monkeypatch):
    script = Path(__file__).resolve().parents[2] / "setup.py"
    spec = importlib.util.spec_from_file_location("password_prompts", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError("visible input")))
    return module


def test_admin_retry_does_not_echo_or_offer_a_default(wizard, monkeypatch, capsys):
    accepted = "synthetic value only"
    read = Mock(side_effect=["short-demo", "", accepted])
    monkeypatch.setattr(getpass, "getpass", read)
    assert wizard.ask_password("Admin password") == accepted
    assert [call.args for call in read.call_args_list] == [("  Admin password: ",)] * 3
    console = capsys.readouterr()
    assert "at least 12 characters" in console.out
    assert "required" in console.out
    assert "short-demo" not in console.out + console.err
    assert accepted not in console.out + console.err


def test_hidden_prompt_keeps_generation_and_optional_smtp(wizard, monkeypatch):
    read = Mock(side_effect=["", "example", EOFError(), EOFError()])
    monkeypatch.setattr(getpass, "getpass", read)
    assert wizard.ask_password("Admin password") == ""
    assert wizard.ask_password("SMTP password", minimum=0) == "example"
    assert wizard.ask_password("SMTP password", minimum=0) == ""
    with pytest.raises(SystemExit, match="required"):
        wizard.ask_password("Database password", required=True)


def test_missing_hidden_input_stops_before_getpass_fallback(wizard, monkeypatch):
    def unavailable(_prompt):
        warnings.warn("No private terminal", getpass.GetPassWarning)
        pytest.fail("getpass would have switched to visible input")

    monkeypatch.setattr(getpass, "getpass", unavailable)
    with pytest.raises(SystemExit, match="terminal"):
        wizard.ask_password("Admin password")
