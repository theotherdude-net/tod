"""History restore of the disabled default seen in RouterOS 7.25.3 CHR exports."""

import pytest

from app.services.restore_script import (
    RestoreFacts,
    certificate_references,
    comparable,
    management_problems,
    prepare_export,
)

BASE = """# by RouterOS 7.25.3
/ip address
add address=192.0.2.1/24 interface=ether1
/ip service
set api-ssl certificate=router-tls
"""
MENU = "/system keymat-provider\n"
DEFAULT = "add disabled=yes key-size=0 name=default qkd-cache-size=0 qkd-certificate=*0 type=qkd\n"
IDENTITY = "/system identity\nset name=example\n"


def _problems(export):
    facts = RestoreFacts(
        mgmt_ip="192.0.2.1",
        source_ip="192.0.2.2",
        current_export=BASE + IDENTITY,
        certificates={"router-tls"},
        routeros_major=7,
    )
    return management_problems(export, facts)


@pytest.mark.parametrize(
    "line",
    [
        DEFAULT,
        DEFAULT.replace("type=qkd", "\\\n    type=qkd"),
        DEFAULT.replace("certificate", "certi\\\r\n    ficate"),
    ],
)
def test_history_restore_ignores_only_the_inert_provider(line):
    export = BASE + MENU + line + IDENTITY
    assert _problems(export) == []
    assert certificate_references(export) == {"router-tls"}
    assert prepare_export(export) == BASE + IDENTITY
    assert comparable(export) == comparable(BASE + IDENTITY)


@pytest.mark.parametrize(
    ("before", "after", "missing"),
    [
        ("disabled=yes", "disabled=no", "*0"),
        ("name=default", "name=custom", "*0"),
        ("key-size=0", "key-size=16", "*0"),
        ("*0", "*1", "*1"),
        ("*0", "provider-tls", "provider-tls"),
        ("type=qkd", "type=qkd comment=custom", "*0"),
        ("/system keymat-provider", "/other", "*0"),
    ],
)
def test_other_provider_commands_still_require_their_certificates(before, after, missing):
    export = BASE + (MENU + DEFAULT).replace(before, after)
    assert prepare_export(export) == export
    assert comparable(export) != comparable(BASE)
    assert any(f"certificate {missing!r}" in p for p in _problems(export))


def test_default_does_not_hide_a_real_provider_or_change_its_wrapping():
    custom = DEFAULT.replace("name=default", "name=custom").replace("*0", "router-\\\n    tls")
    export = BASE + MENU + DEFAULT + custom + IDENTITY
    expected = BASE + MENU + custom + IDENTITY
    assert _problems(export) == []
    assert prepare_export(export) == expected
    assert comparable(export) == comparable(expected)
    assert comparable(export) != comparable(BASE + IDENTITY)


@pytest.mark.parametrize("name", ["*0", "missing-tls"])
def test_default_does_not_excuse_a_missing_api_ssl_certificate(name):
    export = BASE.replace("router-tls", name) + MENU + DEFAULT
    assert certificate_references(export) == {name}
    assert any(f"certificate {name!r}" in p for p in _problems(export))


def test_default_alone_is_not_a_configuration():
    assert _problems(MENU + DEFAULT) == ["the backup contains no configuration commands"]


def test_default_does_not_hide_a_real_provider_with_a_missing_certificate():
    custom = DEFAULT.replace("name=default", "name=custom").replace("*0", "provider-tls")
    export = BASE + MENU + custom + DEFAULT
    assert prepare_export(export) == BASE + MENU + custom
    assert certificate_references(export) == {"router-tls", "provider-tls"}
    assert any("certificate 'provider-tls'" in p for p in _problems(export))


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_wrapped_text_is_not_a_menu_header(ending):
    # A physical line that starts with "/" can still belong to the prior command.
    export = BASE + "/system note\nset note=\\\n" + MENU + DEFAULT
    wrapped = export.replace("\n", ending)
    assert prepare_export(wrapped) == export
    assert "*0" in certificate_references(wrapped)
