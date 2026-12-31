from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from tod_local.client import Client


class LogTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        key = Path(tmp.name) / "key"
        key.write_text("mktp_example")
        key.chmod(0o600)
        self.tenant, self.device = str(uuid4()), str(uuid4())
        self.c = Client(
            dict(tenant=self.tenant, key_file=str(key), origin="https://example.org", state=tmp.name)
        )

    def reply(self, *items, **more):
        return dict(dict(items=list(items), next=None, redacted=True), **more)

    def row(self, **change):
        return dict(
            dict(
                id=str(uuid4()), received_at="2026-11-18T08:44:00Z", device_id=self.device,
                source="syslog", severity=3, program="system,error", truncated=False,
                message="login failure for user guest from 192.0.2.17 via ssh",
                attributes={"host": "r1"}, source_address="192.0.2.1", match="bound",
            ),
            **change,
        )  # fmt: skip

    def test_request_is_scoped_bounded_and_asks_for_redaction(self):
        self.c.get = Mock(return_value=self.reply(self.row()))
        out = self.c.logs(self.device, minutes=30, term="login failure")
        path, params = self.c.get.call_args.args[0], self.c.get.call_args.kwargs
        self.assertEqual(path, "telemetry/events")
        self.assertEqual(
            {k: params[k] for k in ("device_id", "redacted", "limit", "text")},
            dict(device_id=self.device, redacted="true", limit=50, text="login failure"),
        )
        self.assertRegex(params["from"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
        self.assertTrue(out["untrusted"])
        self.assertEqual(out["tenant"], self.tenant)
        self.assertEqual(
            out["items"],
            [
                dict(
                    received_at="2026-11-18T08:44:00Z", source="syslog", severity=3,
                    program="system,error", truncated=False,
                    message="login failure for user guest from 192.0.2.17 via ssh",
                )
            ],
        )  # fmt: skip
        self.assertIn("untrusted", " ".join(out["gaps"]).lower())
        self.assertIn("redact", " ".join(out["gaps"]).lower())
        self.assertNotIn("text", self.c.logs(self.device) and self.c.get.call_args.kwargs)

    def test_refuses_text_the_server_did_not_redact(self):
        # An older server ignores the parameter and would return raw text.
        for reply in (self.reply(self.row(), redacted=False), dict(items=[self.row()], next=None)):
            self.c.get = Mock(return_value=reply)
            with self.assertRaises(ValueError):
                self.c.logs(self.device)

    def test_bounds(self):
        self.c.get = Mock(return_value=self.reply())
        for bad in (
            dict(minutes=0), dict(minutes=1441), dict(term="a"), dict(term="x" * 81),
            dict(term="two\nlines"),
        ):  # fmt: skip
            with self.assertRaises(ValueError):
                self.c.logs(self.device, **bad)
        with self.assertRaises(ValueError):
            self.c.logs("not-a-device")
        self.c.get.assert_not_called()
        out = self.c.logs(self.device)
        self.assertEqual(out["items"], [])
        self.assertIn("No stored events", " ".join(out["gaps"]))
        # Long device text is cut, and other devices' rows are refused.
        self.c.get = Mock(return_value=self.reply(self.row(message="m" * 2048), next="1.a"))
        out = self.c.logs(self.device)
        self.assertEqual(len(out["items"][0]["message"]), 500)
        self.assertTrue(out["items"][0]["truncated"] and out["more"])
        self.c.get = Mock(return_value=self.reply(self.row(device_id=str(uuid4()))))
        with self.assertRaises(ValueError):
            self.c.logs(self.device)

    def test_partial_search_is_stated(self):
        # The server examines a bounded number of rows for a text search.
        self.c.get = Mock(
            return_value=self.reply(next="1.a", searched_to="2026-11-18T08:00:00Z")
        )
        out = self.c.logs(self.device, term="needle")
        self.assertTrue(out["more"])
        self.assertIn("2026-11-18T08:00:00Z", " ".join(out["gaps"]))
        self.assertNotIn("No stored events", " ".join(out["gaps"]))

    def test_trap_keeps_its_oid_only(self):
        self.c.get = Mock(
            return_value=self.reply(
                self.row(source="trap", message="link down", severity=3, program=None,
                         attributes={"trap_oid": "1.3.6.1.6.3.1.1.5.3", "varbinds": [["1.3", "string", "x"]]})
            )
        )  # fmt: skip
        item = self.c.logs(self.device)["items"][0]
        self.assertEqual(item["trap_oid"], "1.3.6.1.6.3.1.1.5.3")
        self.assertNotIn("varbinds", item)
