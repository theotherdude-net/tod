from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from tod_local.client import Client, pick
from tod_local.memory import Journal, search_private


class ContextTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.key = self.base / "key"
        self.key.write_text("mktp_example")
        self.key.chmod(0o600)
        self.tenant = str(uuid4())
        self.device = str(uuid4())
        self.config = dict(
            tenant=self.tenant,
            key_file=str(self.key),
            origin="https://example.org",
            state=str(self.base),
        )
        self.c = Client(self.config)

    def journal(self, t, k):
        j = Journal(self.base, self.c.origin, t, k)
        self.addCleanup(j.db.close)
        return j

    def test_isolated_journals_and_deleted_devices(self):
        a = self.journal(self.tenant, "one")
        uid = a.add(self.device, "note", "Overlapping address 192.0.2.1")
        self.assertEqual(self.journal(str(uuid4()), "one").read({self.device}), [])
        self.assertEqual(self.journal(self.tenant, "two").read({self.device}), [])
        self.assertEqual(a.read(set()), [])
        self.assertEqual(a.read({self.device})[0]["id"], uid)
        self.assertEqual(a.delete(uid), 1)
        self.assertEqual(a.read({self.device}), [])

    def test_fail_closed_on_revoke_or_tenant_mismatch(self):
        self.c.journal = Mock()
        self.c.get = Mock(side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            self.c.query("memory", term="example")
        self.c.get = Mock(
            return_value=dict(tenant_id=str(uuid4()), items=[], more=False)
        )
        with self.assertRaises(ValueError):
            self.c.query("memory", term="example")
        self.c.journal.assert_not_called()

    def test_credentials_and_free_text_excluded(self):
        row = dict(
            message="private",
            raw_line="private",
            password="private",
            facts={"raw": "private", "added": 3},
        )
        for kind in ["inventory", "alerts", "history", "topology"]:
            self.assertNotIn("private", str(pick(row, kind)))
        with self.assertRaises(ValueError):
            self.journal(self.tenant, "one").add(
                self.device, "note", "password = example"
            )

    def test_limits_and_private_files(self):
        for n in [0, 51]:
            with self.assertRaises(ValueError):
                self.c.query("inventory", limit=n)
        with self.assertRaises(ValueError):
            Client(dict(self.config, origin="http://localhost"))
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            Client(self.config)

    def test_private_journal_literal_match(self):
        rows = [dict(kind="alert"), dict(kind="recovered")]
        self.assertEqual(search_private(rows, "Alert"), rows[:1])
        with self.assertRaises(ValueError):
            self.c.query("memory", term="%")

    def test_topology_direction_requires_explicit_evidence(self):
        self.c.get = Mock(
            return_value=dict(
                nodes=[
                    dict(id="a", hostname="gateway"),
                    dict(id="b", hostname="radio"),
                ],
                edges=[
                    dict(source="a", target="b", label=label, **flags)
                    for label, flags in [
                        ("Upstream", {}),
                        ("UniFi uplink", dict(directed=False)),
                        ("shared subnet", {}),
                        ("WireGuard route", dict(directed=True)),
                    ]
                ],
            )
        )
        rows = self.c.query("topology")["items"]
        self.assertEqual([r["upstream"] for r in rows], [None, None, None, "gateway"])
        self.assertEqual(rows[-1]["downstream"], "radio")
        self.assertEqual(rows[1]["relationship"], "neighbor")

    def test_capture_filters_endpoints_without_expanding_device_scope(self):
        import json

        j = self.journal(self.tenant, "one")
        parent, removed = str(uuid4()), str(uuid4())
        j.add(parent, "note", "different device")
        j.add(
            self.device,
            "topology",
            json.dumps(dict(outgoing=[removed], upstream=[parent])),
        )
        j.add(self.device, "topology", '{"outgoing":[]}')
        visible = Mock(return_value={parent, self.device})
        legacy, current = j.read({self.device}, visible)
        visible.assert_called_once_with()
        self.assertEqual(
            json.loads(current["text"]), dict(outgoing=[], upstream=[parent], omitted=1)
        )
        self.assertEqual(json.loads(legacy["text"]), dict(outgoing=[], omitted=0))
