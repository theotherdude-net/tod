"""Callers that pass log text on, such as the companion, ask for it redacted."""

import pytest

from .test_telemetry_events_api import logs  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
S = "Zq7-fixture-Secret9"


async def test_redacted_reads_replace_secrets_in_text_and_attributes(logs):  # noqa: F811
    s = logs
    await s["add"](
        f"system,info password={S} set by admin", attributes=f'{{"host":"r1","note":"token: {S}"}}'
    )
    varbinds = f'[["1.3.6.1.4.1.14988.1.1.99.1","string","community {S}"],["1.3.6.1.2.1.2.2.1.1.7","integer","7"]]'
    await s["add"](
        "Unknown trap", source="trap", age=90,
        attributes=f'{{"trap_oid":"1.3.6.1.4.1.14988.1.1.99.0.7","varbind_count":2,"varbinds":{varbinds}}}',
    )  # fmt: skip
    plain = await s["get"]()
    assert S in plain.text and "redacted" not in plain.json()
    r = await s["get"](redacted="true")
    body = r.json()
    assert r.status_code == 200 and body["redacted"] is True and S not in r.text
    line, trap = body["items"]
    assert line["message"] == "system,info password=[redacted] set by admin"
    assert line["attributes"] == {"host": "r1", "note": "token: [redacted]"}
    # Structure and non-text values survive.
    assert trap["attributes"]["varbinds"] == [
        ["1.3.6.1.4.1.14988.1.1.99.1", "string", "community [redacted]"],
        ["1.3.6.1.2.1.2.2.1.1.7", "integer", "7"],
    ]
    assert trap["attributes"]["varbind_count"] == 2
    # Search still runs on the stored text, so a redacted read can find by a secret
    # the caller already knows, and still does not echo it.
    found = await s["get"](redacted="true", text=S)
    assert len(found.json()["items"]) == 1 and S not in found.text
