"""Exercise the workflow's tag policy without calling a registry."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Release(unittest.TestCase):
    def tags(self, version, ref, event="push"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "VERSION").write_text("10.0.0")
            (path / "RELEASE").write_text(version)
            return subprocess.run(
                ["bash", str(ROOT / "scripts/release_tags.sh")],
                cwd=path,
                capture_output=True,
                text=True,
                env={**os.environ, "GITHUB_REF_NAME": ref, "GITHUB_EVENT_NAME": event},
            )

    def test_candidate_only_gets_its_own_tag(self):
        result = self.tags("10.0.0-rc.1", "v10.0.0-rc.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["10.0.0-rc.1"])

    def test_stable_gets_latest_last(self):
        self.assertEqual(
            self.tags("10.0.0", "v10.0.0").stdout.split(), ["10.0.0", "latest"]
        )

    def test_wrong_tag_or_bad_version_fails_closed(self):
        for version, tag in [
            ("10.0.0-rc.1", "v10.0.0"),
            ("10.0.0", "v10.0.0-rc.1"),
            ("10.0.0-rc.1", "v10.0.0-rc.2"),
            ("10.0.1", "v10.0.1"),
            ("10.0.0-rc.0", "v10.0.0-rc.0"),
            ("10.0.0-rc.01", "v10.0.0-rc.01"),
        ]:
            result = self.tags(version, tag)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")

    def test_manual_validation_does_not_require_a_tag(self):
        result = self.tags("10.0.0-rc.2", "main", "workflow_dispatch")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "10.0.0-rc.2")


if __name__ == "__main__":
    unittest.main()
