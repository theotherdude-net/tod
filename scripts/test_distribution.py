"""Check the files an operator receives from a release build."""

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
RELEASE = (ROOT / "RELEASE").read_text().strip()


class Distribution(unittest.TestCase):
    def test_stack_overview_matches_the_frontend_runtime_and_agent_builds(self):
        packages = json.loads((ROOT / "frontend/package-lock.json").read_text())[
            "packages"
        ]
        react = packages["node_modules/react"]["version"]
        self.assertEqual(packages["node_modules/react-dom"]["version"], react)

        def table(name):
            text = (ROOT / name).read_text()
            return text.split("## Tech Stack\n", 1)[1].split("\n---\n", 1)[0]

        overview = table("README.md")
        self.assertEqual(table("docs/README.md"), overview.replace("](docs/", "]("))
        go = (ROOT / "poller/go.mod").read_text().split("\ngo ", 1)[1].split()[0]
        self.assertIn(f"Go {go.rsplit('.', 1)[0]}", overview)
        architecture = (ROOT / "docs/ARCHITECTURE.md").read_text()
        for page in (overview, architecture):
            self.assertRegex(page, rf"\bReact {react.split('.')[0]}\b")
            self.assertNotIn("Framer Motion", page)
            self.assertIn("TypeScript", page)
            self.assertIn("Rust", page)
            self.assertIn("Xpra", page)
        self.assertIn(
            "| Poller WinBox tunnels | 49000–49100 | Internal only |", architecture
        )

    def test_instructions_belong_to_this_release(self):
        guides = ROOT / "docs/website/agents"
        bundles = sorted(p.name for p in guides.iterdir() if p.is_dir())
        self.assertEqual(bundles, [RELEASE])
        self.assertEqual(len(list((guides / RELEASE).glob("*.md"))), 16)
        self.assertIn(
            f"tod-{RELEASE}.tar.gz",
            (guides / RELEASE / "install.md").read_text(),
        )

    def test_help_links_use_the_bundled_manual_and_issue_forms(self):
        repo = "https://github.com/theotherdude-net/tod"
        home = (ROOT / "docs/website/index.html").read_text()
        chooser = (ROOT / ".github/ISSUE_TEMPLATE/config.yml").read_text()
        for page in (home, chooser):
            self.assertNotIn(f"{repo}/discussions", page)
        self.assertIn(f'href="{repo}/issues/new/choose"', home)
        for path in ("docs/10/manual.md", "docs/SECURITY.md"):
            self.assertTrue((ROOT / path).is_file())
            self.assertIn(f"{repo}/blob/main/{path}", chooser)
        self.assertIn(
            "mailto:support@theotherdude.net", (ROOT / "docs/SECURITY.md").read_text()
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
