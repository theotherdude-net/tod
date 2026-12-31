"""Pattern redaction for text that leaves the log view. Synthetic secrets only."""

import json
from unittest.mock import patch

import pytest

from app.services.redaction import contains_secret, redact
from app.services.rks_evidence import matches

S = "Zq7-fixture-Secret9"
LINES = [
    f"system,info password={S}",
    f"ppp secret changed, password: {S}",
    f'script,info "password is {S}"',
    f"user admin set Password {S} for ppp1",
    f"passphrase={S} on wlan1",
    f'wireless,info wpa2-pre-shared-key="{S}" changed',
    f"ipsec identity secret={S}",
    f"snmp community {S} added by admin",
    f"snmp,info community={S} addresses=192.0.2.0/24",
    f"token: {S}",
    f"api token={S} created",
    f"api_key={S}",
    f"api-key: {S}",
    f"private key = {S}",
    f"private-key={S}",
    f"Authorization: Bearer {S}",
    f"fetch: bearer {S} rejected",
    f"fetch,info downloading https://backup:{S}@198.51.100.7/export.rsc",
    f"tool fetch url=ftp://{S}@198.51.100.7/a mode=ftp",
    f"key created mktp_{S}",
    f"radius secret='{S} with spaces' timeout=3s",
    f"l2tp ipsec-secret={S} use-ipsec=yes",
]
CLEAN = [
    "interface,info ether7 link down",
    "system,error,critical login failure for user guest from 192.0.2.17 via ssh",
    "dhcp,info dhcp1 assigned 198.51.100.20 for 00:00:5E:00:53:01 host-a",
    "see https://192.0.2.1/status?page=2",
    "user admin logged in from 198.51.100.4 via winbox",
]


@pytest.mark.parametrize("line", LINES)
def test_secret_values_are_replaced(line):
    out = redact(line)
    assert S not in out and "[redacted]" in out
    assert contains_secret(line)
    assert redact(out) == out


def test_enough_lines():
    assert len(LINES) >= 20


@pytest.mark.parametrize("line", CLEAN)
def test_ordinary_lines_are_unchanged(line):
    assert redact(line) == line and not contains_secret(line)


def test_what_remains_readable():
    assert redact(f"system,info password={S} for user admin from 192.0.2.9") == (
        "system,info password=[redacted] for user admin from 192.0.2.9"
    )
    assert redact(f"https://backup:{S}@198.51.100.7/export.rsc") == (
        "https://[redacted]@198.51.100.7/export.rsc"
    )
    assert redact(f"Authorization: Bearer {S}") == "Authorization: Bearer [redacted]"
    assert redact("") == ""
    # The word after a bare credential word goes too. Losing a word is the safe direction.
    assert redact("ppp secret changed by admin") == "ppp secret [redacted] by admin"
    assert (
        redact(f"radius secret='{S} with spaces' timeout=3s")
        == "radius secret=[redacted] timeout=3s"
    )


@patch("app.services.rks_evidence.subprocess.run")
def test_no_secret_reaches_rks_input(run):
    run.return_value.stdout = "\n".join(
        json.dumps(dict(version=1, ok=True, result=r)) for r in [{}] * (len(LINES) + 1) + [[]]
    )
    assert matches([dict(kind="log", message=redact(line)) for line in LINES], "ether7") == []
    sent = run.call_args.kwargs["input"]
    assert "[redacted]" in sent and S.casefold() not in sent.casefold()
