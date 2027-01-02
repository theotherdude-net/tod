"""Keep enrollment, the shared manual and the agent's instructions aligned."""

import unittest

import build_agent_docs as build


def read(path):
    return (build.ROOT / path).read_text(encoding="utf-8")


class CertificateGuide(unittest.TestCase):
    def test_single_router_default_and_first_use_are_distinct(self):
        short = read("docs/guide/site/manual.txt").split("## devices |", 1)[1].split("\n## ", 1)[0]
        for guide in (short, read("docs/10/devices.md"), read("docs/CONFIGURATION.md"), read("docs/SECURITY.md")):
            with self.subTest(guide=guide[:32]):
                self.assertIn("**Verify fingerprint before login** is the default", guide)
                self.assertIn("trusts the first key", guide)
                self.assertIn("TLS (automatic)", guide)
        self.assertIn("Add Multiple", short)
        self.assertIn("API clients", read("docs/CONFIGURATION.md"))

    def test_manual_and_reference_explain_the_first_login(self):
        manual = read("docs/guide/site/manual.txt")
        short = manual.split("## devices |", 1)[1].split("\n## ", 1)[0]
        self.assertLess(
            short.index("Verify fingerprint before login"),
            short.index("Choose **Add Device**"),
        )
        for guide in (short, read("docs/10/devices.md")):
            for term in (
                "Verify fingerprint before login",
                "trusted WinBox",
                "api-ssl",
                "System → Certificates",
                "SHA-256",
                "public key",
                "TLS (automatic)",
            ):
                self.assertIn(term, guide)

    def test_agent_treats_verified_devices_separately_from_bulk(self):
        for guide in (build.prompt("devices"), read("docs/CONFIGURATION.md")):
            for term in (
                "verify_first",
                "expected_certificate_sha256",
                "POST /api/tenants/{tenant_id}/devices",
                "bulk",
            ):
                self.assertIn(term, guide)
        self.assertIn("do not retry", build.prompt("devices").lower())

    def test_upgrade_does_not_require_a_second_install(self):
        target = f"V{build.VERSION}"
        for guide in (
            build.prompt("upgrade"),
            read("docs/10/install-and-upgrade.md"),
            read("docs/DEPLOYMENT.md"),
        ):
            for term in ("V10.0.1", target, "schema 088", "in place"):
                self.assertIn(term, guide)
        self.assertIn("before login", read("docs/10/release-notes.md"))
