"""The installer shown in Windows must match the agent that it contains."""

import re
from pathlib import Path
import tempfile
import unittest

import bump_version as versions


class InstallerVersion(unittest.TestCase):
    def test_windows_setup_tracks_the_agent(self):
        root = versions.REPO_ROOT / "remote-agent"
        version = re.search(
            r'(?m)^version = "([\d.]+)"$', (root / "Cargo.toml").read_text()
        )[1]
        setup = root / "installer/windows"
        locations = [loc for loc in versions.LOCATIONS if loc.path.parent == setup]

        def check_metadata(folder, release):
            rc = (folder / "setup.rc").read_text()
            for kind in ("File", "Product"):
                self.assertIn(
                    f"{kind.upper()}VERSION {release.replace('.', ',')},0\n", rc
                )
                self.assertIn(f'VALUE "{kind}Version", "{release}\\0"', rc)
            manifest = (folder / "setup.manifest").read_text()
            self.assertIn(
                f'name="TheOtherDude.AgentSetup" version="{release}.0"', manifest
            )
            self.assertIn(
                'name="Microsoft.Windows.Common-Controls" version="6.0.0.0"', manifest
            )

        check_metadata(setup, version)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            for name in ("setup.rc", "setup.manifest"):
                (target / name).write_bytes((setup / name).read_bytes())
            for loc in locations:
                original = loc.path
                try:
                    loc.path = target / original.name
                    self.assertEqual(loc.current(), version)
                    loc.bump("13.14.15")
                    self.assertEqual(loc.current(), "13.14.15")
                finally:
                    loc.path = original
            check_metadata(target, "13.14.15")
