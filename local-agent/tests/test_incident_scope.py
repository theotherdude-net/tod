import unittest
from datetime import datetime, timedelta, UTC
from unittest.mock import Mock
from uuid import uuid4

from tod_local.assessment import diagnose
from tod_local.incident import explain, review


class IncidentTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(UTC)
        self.row = dict(
            tenant_id=str(uuid4()),
            device_id=str(uuid4()),
            id=str(uuid4()),
            cutoff=self.now.isoformat(),
            kind="remote_snmp",
            affected=1,
            health_at=self.now.isoformat(),
            maintenance_at=None,
            change_at=None,
            firmware_at=self.now.isoformat(),
        )
        self.client = Mock(
            tenant=self.row["tenant_id"], base="https://fixture.invalid/"
        )
        self.client.get.return_value = self.row

    def test_no_identifiers_reports_or_raw_reply(self):
        self.row["resolutions"] = [{"report": "untrusted text"}]
        generate = Mock(side_effect=["firmware caused this", "1"])
        result = explain(self.row, generate)
        self.assertEqual(result["finding"], "path")
        self.assertTrue(result["model_verified"])
        self.assertEqual(result["cause"], "unknown")
        self.assertEqual(len(result["correlations"]), 1)
        for text in (
            "untrusted text",
            "firmware caused this",
            self.row["id"],
            self.row["device_id"],
        ):
            self.assertNotIn(text, str(generate.call_args_list) + str(result))

    def test_conflicting_explanations_are_rejected(self):
        for kind, count, expected in [
            ("offline", 1, "single"),
            ("offline", 4, "multi"),
            ("remote_snmp", 2, "path"),
        ]:
            result = explain(
                dict(self.row, kind=kind, affected=count),
                Mock(side_effect=["7", "invalid"]),
            )
            self.assertEqual(result["finding"], expected)
            self.assertEqual(result["affected"], count)
            self.assertFalse(result["model_verified"])

    def test_health_cutoff(self):
        for seconds, expected in [(60, "path"), (61, "gap"), (-1, "gap")]:
            row = dict(
                self.row, health_at=(self.now - timedelta(seconds=seconds)).isoformat()
            )
            self.assertEqual(explain(row)["finding"], expected)
        self.assertEqual(explain(dict(self.row, health_at=None))["finding"], "gap")

    def test_wrong_identity_stops_before_inference(self):
        generate = Mock()
        for key in ("tenant_id", "id", "device_id"):
            self.client.get.return_value = dict(self.row, **{key: str(uuid4())})
            with self.assertRaises(ValueError):
                review(self.client, self.row["id"], generate, self.row["device_id"])
        generate.assert_not_called()

    def test_current_remote_failure_is_not_device_offline(self):
        device = self.row["device_id"]
        event = dict(
            self.row,
            metric=f"agent:{uuid4()}:snmp:{device}",
            status="firing",
            fired_at=self.row["cutoff"],
        )
        self.client.get.side_effect = [
            dict(id=device, last_seen=self.row["cutoff"], status="online"),
            dict(items=[event], total=1),
            self.row,
        ]
        result = diagnose(self.client, device)
        self.assertEqual(result["opening"]["assessment"]["finding"], "path")
        self.assertEqual(result["signals"], ["online"])
        self.assertNotIn(event["metric"], str(result))
