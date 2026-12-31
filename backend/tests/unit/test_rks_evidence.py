import json
from unittest.mock import patch

from unittest import TestCase

from app.routers.events import IncidentNote
from app.services.rks_evidence import matches


class EvidenceTests(TestCase):
    def test_report_defaults_and_rejected_text(self):
        note = IncidentNote(body="  Link restored  ")
        assert note.body == "Link restored" and not note.share_evidence and not note.resolution
        for body in ("", "one\ntwo", "password=hunter", "x" * 501):
            with self.assertRaises(ValueError):
                IncidentNote(body=body)

    @patch("app.services.rks_evidence.subprocess.run")
    def test_only_authorized_rows_and_public_commands(self, run):
        def reply(result):
            return json.dumps(dict(version=1, ok=True, result=result))

        run.return_value.stdout = "\n".join(
            [reply({})] * 2 + [reply([{"data": {"body": "elsewhere"}}])]
        )
        assert matches([{"kind": "alert"}], "alert") == []
        commands = [json.loads(x) for x in run.call_args.kwargs["input"].splitlines()]
        assert all(c["version"] == 1 for c in commands)
        assert [c["command"]["method"] for c in commands] == [
            "table.create",
            "record.insert",
            "record.search",
        ]
        run.return_value.stdout = ""
        with self.assertRaises(ValueError):
            matches([], "alert")
        with self.assertRaises(ValueError):
            matches([{}] * 201, "alert")
