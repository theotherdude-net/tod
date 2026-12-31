import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from tod_local.msp import search


class GrantTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "grants.json"
        self.site = str(uuid4())
        self.tenant = str(uuid4())
        self.path.write_text(json.dumps({"grants": {"office": {"site": self.site}}}))
        self.path.chmod(0o600)

    @patch("tod_local.msp.Client")
    def test_explicit_aliases_only(self, client):
        for names in ([], ["office", "office"], ["office", "other"], ["../office"]):
            with self.assertRaises(ValueError):
                search(self.path, names, "offline")
        client.assert_not_called()

    @patch("tod_local.msp.Client")
    def test_read_again_and_fail_closed(self, factory):
        api = factory.return_value
        api.tenant = self.tenant
        api.base = "https://example.invalid/"
        result = dict(tenant_id=self.tenant, site_id=self.site, items=[], more=False)
        api.get.side_effect = [
            result,
            dict(result, tenant_id=str(uuid4())),
            dict(result, site_id=str(uuid4())),
        ]
        self.assertEqual(
            search(self.path, ["office"], "offline")["sites"][0]["items"], []
        )
        for _ in range(2):
            with self.assertRaises(ValueError):
                search(self.path, ["office"], "offline")
        self.assertEqual(api.get.call_count, 3)
        self.path.write_text('{"grants":{}}')
        with self.assertRaises(ValueError):
            search(self.path, ["office"], "offline")
        api.journal.assert_not_called()
