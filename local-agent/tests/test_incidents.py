from unittest import TestCase
from tod_local.client import pick
from tod_local.memory import incident_timeline


class Incidents(TestCase):
    def test_context_is_not_a_second_outage(self):
        def event(key, kind, hour, **facts):
            return dict(
                id=key, kind=kind, at=f"2026-01-01T{hour:02}:00:00Z", facts=facts
            )

        report = event(
            "n", "team_resolution", 16, incident_id="a", report="Replaced cable"
        )
        rows = [
            event("a", "alert", 10),
            event("a", "recovered", 11),
            report,
            event("f", "dependency_changed", 12),
            event("g", "dependency_changed", 13),
            event("b", "alert", 10),
            event("b", "recovered", 11),
            event("c", "config_change", 9),
            event("d", "config_change", 5),
            event("e", "resolution", 11),
        ]
        result = incident_timeline(rows, [report])
        self.assertEqual([r["id"] for r in result], ["n", "f", "a", "e", "a", "c"])
        self.assertEqual(incident_timeline(rows, []), [])
        self.assertEqual(pick(report, "history")["facts"], report["facts"])
        self.assertEqual(pick({**report, "kind": "alert"}, "history")["facts"], {})

    def test_changes_allow_only_kind_specific_metadata(self):
        for kind, expected in [
            ("config_change", {"areas": ["dns"]}),
            (
                "dependency_changed",
                {"operation": "assigned", "upstream": "edge", "upstream_id": "a"},
            ),
        ]:
            facts = dict(
                areas=["dns"],
                operation="assigned",
                upstream="edge",
                upstream_id="a",
                raw_line="private",
                summary="private",
            )
            self.assertEqual(
                pick(dict(kind=kind, facts=facts), "history")["facts"], expected
            )
