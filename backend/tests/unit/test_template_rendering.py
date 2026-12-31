"""A template never reaches a router with a hole where a value should be."""

import sys

import pytest

from app.services import routeros_proxy
from app.services.template_service import TemplateRenderError, render_template_bounded

linux = pytest.mark.skipif(sys.platform != "linux", reason="the renderer's memory limit is Linux's")
DEVICE = {"hostname": "edge", "ip_address": "192.0.2.1", "model": "RB5009"}


async def render(content, variables=None, flags=()):
    return await render_template_bounded(content, DEVICE, variables or {}, flags)


@linux
@pytest.mark.parametrize(
    "content,name",
    [
        ("/ip dns set servers={{ dns }}", "dns"),
        ("/ip dns set servers={{ dns | trim }}", "dns"),
        ("/system identity set name={{ device.hostnme }}", "hostnme"),
    ],
)
async def test_missing_value_is_refused_by_name(content, name):
    with pytest.raises(TemplateRenderError, match=name):
        await render(content)


@linux
@pytest.mark.parametrize(
    "content,expected",
    [
        ("a={{ note | default('none') }}", "a=none"),
        ("{% if note is defined %}a{% else %}b{% endif %}", "b"),
        ("{% if note %}a{% else %}b{% endif %}", "b"),
        ("name={{ device.hostname }}", "name=edge"),
    ],
)
async def test_optional_values_still_render(content, expected):
    assert await render(content) == expected


@linux
async def test_a_deliberately_blank_value_is_allowed():
    assert await render("comment={{ note }}", {"note": ""}) == "comment="


@linux
@pytest.mark.parametrize(
    "value,on", [("true", True), ("yes", True), ("false", False), ("0", False)]
)
async def test_a_yes_or_no_value_decides_a_condition(value, on):
    content = "{% if log %}on{% else %}off{% endif %} log={{ log }} {{ log == '" + value + "' }}"
    expected = f"{'on' if on else 'off'} log={value} True"
    assert await render(content, {"log": value}, ["log"]) == expected


@pytest.mark.parametrize(
    "line,command,args",
    [
        ("/ip/address/print", "/ip/address/print", None),
        (
            '/ip/address/add address=192.0.2.1/24 comment="Main office"',
            "/ip/address/add",
            ["=address=192.0.2.1/24", "=comment=Main office"],
        ),
        ("/system/note/set note=don't", "/system/note/set", ["=note=don't"]),
        ('"/system"/reboot now', '"/system"/reboot', ["now"]),
    ],
)
async def test_quoted_values_reach_the_router_whole(monkeypatch, line, command, args):
    sent = []

    async def execute(device_id, name, args=None):
        sent.append((name, args))
        return {"success": True}

    monkeypatch.setattr(routeros_proxy, "execute_command", execute)
    await routeros_proxy.execute_cli("device", line)
    assert sent == [(command, args)]


async def test_an_unclosed_quote_is_not_sent(monkeypatch):
    async def execute(*_args, **_kwargs):
        raise AssertionError("sent")

    monkeypatch.setattr(routeros_proxy, "execute_command", execute)
    reply = await routeros_proxy.execute_cli("device", '/ip/address/add comment="Main')
    assert reply["success"] is False and "quot" in reply["error"].lower()
