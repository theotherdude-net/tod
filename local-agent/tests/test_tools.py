"""What a model client can do through the companion: read, and nothing else."""

import asyncio
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from tod_local.server import server

TOOLS = {
    "inventory": {},
    "topology": {},
    "alerts": {},
    "change_history": {"device": "DEVICE"},
    "memory": {"term": "reboot", "device": "DEVICE"},
    "incident_summary": {"device": "DEVICE", "assess_current": True},
    "device_logs": {"device": "DEVICE", "term": "login"},
    "check_status": {"device": "DEVICE"},
    "incident_review": {"device": "DEVICE", "term": "cpu"},
}


class ToolTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        key = Path(tmp.name) / "key"
        key.write_text("mktp_example")
        key.chmod(0o600)
        self.tenant, self.device = str(uuid4()), str(uuid4())
        self.config = json.dumps(
            dict(
                tenant=self.tenant,
                key_file=str(key),
                origin="https://example.org",
                state=tmp.name,
            )
        )
        self.sent = []

    def reply(self, path):
        """An empty answer of the shape each TOD read gives."""
        if path.endswith("/devices/" + self.device):
            return dict(id=self.device, hostname="r1", status="online", last_seen=None)
        if path.endswith("/topology"):
            return dict(nodes=[dict(id=self.device, hostname="r1")], edges=[])
        if path.endswith("/telemetry/events"):
            return dict(items=[], next=None, redacted=True)
        return dict(tenant_id=self.tenant, items=[], total=0, more=False)

    def transport(self, **_):
        test = self

        class Transport:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            @contextmanager
            def stream(self, method, url, json=None, params=None, headers=None):
                test.sent.append((method, urlsplit(url).path))

                class Reply:
                    def raise_for_status(self):
                        pass

                    def iter_bytes(self):
                        yield (
                            __import__("json")
                            .dumps(test.reply(urlsplit(url).path))
                            .encode()
                        )

                yield Reply()

        return Transport()

    def call(self, name, arguments):
        arguments = {
            k: self.device if v == "DEVICE" else v for k, v in arguments.items()
        }

        async def run():
            return await server("fixture").call_tool(name, arguments)

        with (
            patch("tod_local.server.private", return_value=self.config),
            patch("tod_local.client.httpx.Client", self.transport),
        ):
            try:
                asyncio.run(run())
            except Exception:
                # A tool that wanted more than the empty answer still sent its requests.
                pass

    def test_the_tools_are_the_reads_and_no_more(self):
        listed = asyncio.run(server("fixture").list_tools())
        self.assertEqual({t.name for t in listed}, set(TOOLS))
        for tool in listed:
            self.assertTrue(tool.description, tool.name)

    def test_no_tool_changes_anything_in_tod(self):
        base = f"/api/tenants/{self.tenant}/"
        for name, arguments in TOOLS.items():
            before = len(self.sent)
            self.call(name, arguments)
            sent = self.sent[before:]
            self.assertTrue(
                sent, f"{name} asked TOD nothing, so this proves nothing about it"
            )
            for method, path in sent:
                self.assertTrue(path.startswith(base), (name, path))
                # A search sends its term in a body. Every other request is a GET.
                self.assertTrue(
                    method == "GET" or (method == "POST" and path.endswith("/search")),
                    (name, method, path),
                )
        self.assertIn(("POST", base + "evidence/search"), self.sent)
