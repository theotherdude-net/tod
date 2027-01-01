"""Keep the operator manual and the API reference in step with device SSH assignments."""

import unittest

import build_agent_docs as build


class DeviceKeyGuide(unittest.TestCase):
    def test_shared_guide_explains_both_logins(self):
        guide = (build.ROOT / "docs/guide/site/manual.txt").read_text()
        section = guide.split("## credentials |", 1)[1].split("\n## ", 1)[0]
        for term in (
            "SSH key",
            "public key",
            "private key",
            "passphrase",
            "ssh-keygen -t",
            "/user/ssh-keys/import",
            "fingerprint",
            "Use RouterOS login",
            "Replace key",
            "Back up now",
        ):
            self.assertIn(term, section)
        for topic in ("scheduled-backups", "firmware", "remote-access"):
            body = guide.split(f"## {topic} |", 1)[1].split("\n## ", 1)[0]
            self.assertIn("#manual/credentials", body)

    def test_api_and_upgrade_reference(self):
        firmware = (build.ROOT / "docs/FIRMWARE.md").read_text()
        self.assertIn("Settings → Device credentials", firmware)
        self.assertIn('"ssh_credential_profile_id": null', firmware)
        configuration = (build.ROOT / "docs/CONFIGURATION.md").read_text()
        self.assertIn("ssh_credential_profile_id", configuration)
        self.assertIn("Use RouterOS login", configuration)
        self.assertIn("schema 088", build.prompt("upgrade"))
        self.assertIn("schema 088", (build.ROOT / "docs/DEPLOYMENT.md").read_text())
