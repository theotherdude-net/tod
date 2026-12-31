"""Installer format checks. Never installs or changes a service on the test host."""

import hashlib
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

import build_linux as build


class Bundle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / "tod-agent"
        self.body = bytearray(80)
        self.body[:6] = b"\x7fELF\x02\x01"
        self.body[18] = 62
        self.exe.write_bytes(self.body)

    def test_format_and_permissions(self):
        path = build.package(self.exe, self.root, b"fixture")
        self.assertEqual(path.name, "TOD-Agent-V10-linux-x64.run")
        self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        first = path.read_bytes()
        body = subprocess.run(["sh", path, "--verify"], check=True, capture_output=True)
        self.assertIn(b"Verified", body.stdout)
        self.assertEqual(
            first, build.package(self.exe, self.root, b"fixture").read_bytes()
        )
        result = subprocess.run(["sh", path, "--help"], capture_output=True, check=True)
        self.assertIn(b"--remove", result.stdout)
        self.assertIn(b"--license", result.stdout)
        payload = first.split(b"# TOD ARCHIVE\n", 1)[1]
        self.assertIn(hashlib.sha256(payload).hexdigest().encode(), first)
        archive = self.root / "archive.tar.gz"
        archive.write_bytes(payload)
        with tarfile.open(archive) as package:
            self.assertEqual(
                sorted(package.getnames()),
                ["LICENSE", "THIRD-PARTY.txt", "tod-agent", "tod-agent.service"],
            )
            self.assertEqual(package.extractfile("tod-agent").read(), self.body)
            self.assertEqual(package.getmember("tod-agent").mode, 0o755)
            self.assertTrue(all(entry.isfile() and entry.uid == 0 for entry in package))
        path.write_bytes(first[:-5])
        result = subprocess.run(["sh", path, "--verify"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"checksum", result.stderr)

    def test_architecture_from_content_and_strict_inputs(self):
        self.body[18] = 183
        self.exe.write_bytes(self.body)
        self.assertIn("arm64", build.package(self.exe, self.root, b"fixture").name)
        self.body[18] = 3
        for bad in (self.body, b"not an ELF", b"\x7fELF", b"MZ"):
            self.exe.write_bytes(bad)
            with self.assertRaises(ValueError):
                build.package(self.exe, self.root, b"fixture")

    def test_service_uses_only_private_config_and_state(self):
        unit = (build.HERE / "tod-agent.service").read_text()
        for item in (
            "User=tod-agent",
            "Group=tod-agent",
            "UMask=0077",
            "NoNewPrivileges=yes",
            "ProtectSystem=strict",
            "ReadWritePaths=/var/lib/tod-agent",
            "Restart=on-failure",
            "ExecStart=/usr/local/lib/tod-agent/tod-agent /etc/tod-agent/agent.json",
        ):
            self.assertIn(item, unit)
        for item in ("--pair", "--once", "--code-stdin", "Environment=", "CAP_NET_RAW"):
            self.assertNotIn(item, unit)
