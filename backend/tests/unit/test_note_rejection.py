"""Characterization of what an incident note may contain, taken before the rule moved."""

import pytest
from pydantic import ValidationError

from app.routers.events import IncidentNote

REFUSED = [
    "password", "the Password was reset", "passphrase on the ap", "snmp community changed",
    "private key rotated", "private_key", "privateXkey", "client secret expired",
    "token refreshed", "Bearer abc", "mktp_abc123", "api key revoked", "api-key",
    "see https://admin:pw@192.0.2.1/x", "ftp://user@198.51.100.2", "one\ntwo", "tab\there",
    "bell\x07", "x" * 501, "", "   ",
]  # fmt: skip
ACCEPTED = [
    "Link restored", "Replaced ether7 SFP, see https://192.0.2.1/status", "user admin logged in",
    "key exchange failed on peer 3", "Passed to the night shift", "mail to noc@example.net",
    "x" * 500, "Größe geprüft",
    # The rule needs one character inside "private key" and "api key". These pass today.
    "privatekey", "apikey",
]  # fmt: skip


@pytest.mark.parametrize("body", REFUSED)
def test_note_refused(body):
    with pytest.raises(ValidationError):
        IncidentNote(body=body)


@pytest.mark.parametrize("body", ACCEPTED)
def test_note_accepted(body):
    assert IncidentNote(body=f"  {body} ").body == body
