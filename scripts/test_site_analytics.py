"""Verify both website builds without contacting the collector."""

import filecmp
import mmap
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AnalyticsBuild(unittest.TestCase):
    def test_pages_runs_the_browser_check(self):
        pages = (ROOT / ".github/workflows/pages.yml").read_text()
        self.assertIn("--site-analytics", pages)
        self.assertIn('node site/tests/analytics.cjs "$V10_DOWNLOADS"', pages)

    def test_only_the_public_reader_and_agent_guides_change(self):
        with tempfile.TemporaryDirectory() as work:
            preview, site = Path(work) / "preview", Path(work) / "public"
            for target, flags in ((preview, []), (site, ["--site-analytics"])):
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        ROOT / "scripts/build_website.py",
                        "--output",
                        target,
                        "--offline",
                        *flags,
                    ],
                    check=True,
                    timeout=90,
                    stdout=subprocess.DEVNULL,
                )
            self.assertFalse((preview / "analytics.js").exists())
            self.assertTrue(
                filecmp.cmp(preview.with_suffix(".html"), site.with_suffix(".html"), shallow=False)
            )
            with (
                site.with_suffix(".html").open("rb") as stream,
                mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                self.assertEqual(data.find(b"analytics.js"), -1)
                self.assertEqual(data.find(b"/px/beacon"), -1)
            self.assertEqual(
                (site / "analytics.js").read_bytes(), (ROOT / "docs/guide/site/analytics.js").read_bytes()
            )
            for page in site.rglob("*.html"):
                name = page.relative_to(site).as_posix()
                original = (preview / name).read_text()
                self.assertNotIn("analytics.js", original)
                if name in ("index.html", "agents/index.html"):
                    prefix = "../" if name.startswith("agents/") else ""
                    link = f'<script defer src="{prefix}analytics.js"></script>\n'
                    original = original.replace("</body>", link + "</body>")
                self.assertEqual(page.read_text(), original, name)


if __name__ == "__main__":
    unittest.main()
