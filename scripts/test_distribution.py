"""Check the files an operator receives from a release build."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
RELEASE = (ROOT / "RELEASE").read_text().strip()


class Distribution(unittest.TestCase):
    def test_instructions_belong_to_this_release(self):
        guides = ROOT / "docs/website/agents"
        bundles = sorted(p.name for p in guides.iterdir() if p.is_dir())
        self.assertEqual(bundles, [RELEASE])
        self.assertEqual(len(list((guides / RELEASE).glob("*.md"))), 16)
        self.assertIn(
            f"tod-{RELEASE}.tar.gz",
            (guides / RELEASE / "install.md").read_text(),
        )

    def test_go_modules_match_the_repository(self):
        for module in ("poller", "winbox-worker"):
            with self.subTest(module=module):
                first = (ROOT / module / "go.mod").read_text().splitlines()[0]
                self.assertEqual(
                    first, f"module github.com/theotherdude-net/tod/{module}"
                )

    def test_stable_installation_docs_describe_the_released_wizard(self):
        if RELEASE != (ROOT / "VERSION").read_text().strip():
            self.skipTest("Candidate installation instructions may differ")
        for name in (
            "README.md",
            "QUICKSTART.md",
            "docs/README.md",
            "docs/10/release-notes.md",
            "docs/10/install-and-upgrade.md",
            "docs/DEPLOYMENT.md",
            "docs/website/index.html",
        ):
            with self.subTest(name=name):
                text = (ROOT / name).read_text()
                self.assertNotRegex(
                    text, r"(?i)\bRC[. -]?\d+\b|release candidate|documentation preview"
                )
        for label in ("Customize", "Build from source", "setup.py", ".tar.gz.sha256"):
            self.assertIn(label, (ROOT / "QUICKSTART.md").read_text())


if __name__ == "__main__":
    unittest.main()
