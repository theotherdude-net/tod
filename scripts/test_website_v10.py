"""Exercise the same public artifact boundary used by Pages, with no external services."""

import base64
import json
import mmap
import re
import subprocess
import sys
import tempfile
import unittest
from html import unescape
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "scripts/build_website.py"


def assemble(destination):
    return subprocess.run(
        [sys.executable, "-B", BUILDER, "--output", destination, "--offline"],
        cwd=destination.parent,
        text=True,
        capture_output=True,
        timeout=90,
    )


class Publication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.site = Path(work.name) / "Reader with spaces"
        run = assemble(cls.site)
        if run.returncode:
            raise AssertionError(run.stdout + run.stderr)
        cls.html = (cls.site / "index.html").read_text()

    def test_install_checklist_follows_the_named_ci_package(self):
        guide = (self.site / "agents/V10/install.md").read_text()
        version = (ROOT / "RELEASE").read_text().strip()
        release = f"https://github.com/theotherdude-net/tod/releases/tag/v{version}"
        agents = (self.site / "agents/index.html").read_text()
        link = re.search(r'<a href="([^"]+)">Release files on GitHub</a>', agents)
        self.assertIsNotNone(link)
        self.assertEqual(link[1], release)
        tag = link[1].rsplit("/", 1)[1]
        assignment = re.search(r"(?m)^tag=.+$", guide)
        self.assertIsNotNone(assignment)
        self.assertEqual(Template(assignment[0]).substitute(TOD_TAG=tag), f"tag=v{version}")
        for part in (
            "repo=theotherdude-net/tod",
            "tag=$TOD_TAG",
            "Release files on GitHub",
            "https://theotherdude.net/agents/",
            "version=${tag#v}",
            'archive="tod-$version.tar.gz"',
            'https://github.com/$repo/releases/download/$tag',
            '"$base/$archive"',
            '"$base/$archive.sha256"',
            "sha256sum",
            "tar -xzf",
            "cat RELEASE",
            "cat VERSION",
            "QUICKSTART.md",
            "docs/DEPLOYMENT.md",
            "python3 setup.py",
        ):
            with self.subTest(part=part):
                self.assertIn(part, guide)
        self.assertLess(guide.index('sha256sum -c "$archive.sha256"'), guide.index("tar -xzf"))
        self.assertLess(guide.index("cat RELEASE"), guide.index("python3 setup.py"))
        self.assertNotIn("/actions/runs/", guide)
        self.assertNotIn("/latest/", guide)
        for name in ("index.html", "docs/quickstart.html", "docs/agent-install.html", "llms-full.txt"):
            with self.subTest(name=name):
                page = (self.site / name).read_text()
                self.assertIn("theotherdude-net/tod", page)
                self.assertIn("Assets", page)

    def test_one_install_checklist_for_copy_print_fallback_and_download(self):
        expected = (self.site / "agents/V10/install.md").read_text().strip()
        for name in ("index.html", "docs/agent-install.html", "../Reader with spaces.html"):
            with self.subTest(name=name), (self.site / name).open("rb") as stream:
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as content:
                    start = content.find(b"V10 install checklist")
                    self.assertGreaterEqual(start, 0)
                    item = re.search(rb"<pre><code>(.*?)</code></pre>", content[start:start + 20000], re.S)
                    self.assertIsNotNone(item)
                    self.assertEqual(unescape(item[1].decode()).strip(), expected)

    def test_install_agent_can_stop_or_handoff_using_local_information(self):
        guide = (self.site / "agents/V10/install.md").read_text()
        for part in (
            "x86-64", "Docker Engine 24", "Compose 2.17", "Buildx", "Python 3.10",
            ".env.prod", ".env.collector", "volumes", "51820", "127.0.0.1:2222",
            "compact", "standard", "large", "Build from source", "--build-mode source",
            "--database-profile", "--generate-postgres-password", "--no-telemetry",
            "--collector-ip", "proxy-drafts/", "Caddy", "8001/health/ready",
            "healthy", "/api/health", "FIRST_ADMIN_PASSWORD", "Emergency Kit",
        ):
            with self.subTest(part=part):
                self.assertIn(part, guide)
        self.assertNotIn("--admin-password", guide)
        self.assertNotIn("--no-https", guide)

    def test_guides_and_home_share_the_same_reader(self):
        self.assertIn("The Other Dude V10", self.html)
        self.assertEqual(self.html.count('data-step="'), 34)
        self.assertEqual(self.html.count("<figure data-shot="), 53)
        self.assertIn('id="review-block"', self.html)
        self.assertIn('id="paste"', self.html)
        self.assertEqual(len(list((self.site / "docs").glob("*.html"))), 78)
        for slug in ("unifi", "syslog", "flow-setup", "alerts", "dude-import", "channels"):
            self.assertIn(f'id="topic-{slug}"', self.html)
            self.assertTrue((self.site / f"docs/{slug}.html").is_file())

    def test_manual_can_be_read_without_access_to_a_private_repository(self):
        for name in ("index.html", "docs/quickstart.html", "docs/support.html", "llms-full.txt"):
            page = (self.site / name).read_text()
            self.assertFalse("https://github.com/theotherdude-net/tod" in page, name)
        footer = self.html.split("<footer>", 1)[1].split("</footer>", 1)[0]
        self.assertIn('href="#manual/release-notes"', footer)
        support = (self.site / "docs/support.html").read_text()
        self.assertIn('href="mailto:support@theotherdude.net"', support)
        self.assertIn("docs/SECURITY.md", support)
        start = (self.site / "docs/quickstart.html").read_text()
        self.assertIn(".tar.gz.sha256", start)
        self.assertIn("same build", start)

    def test_guide_links_describe_the_build_being_shown(self):
        home = self.html.split('id="welcome"', 1)[1].split("</footer>", 1)[0]
        self.assertIn('<span class="edition">The Other Dude V10</span>', home)
        self.assertNotIn("documentation preview", self.html)
        self.assertNotIn("private V10 test package", self.html)
        self.assertIn("Setup guide", home)
        self.assertNotIn("tod/releases", home)
        self.assertNotIn("release contact", self.html)
        self.assertNotIn("optional WinBox worker", self.html)
        self.assertIn("V10 source archive", self.html)
        self.assertIn("trusted SHA-256 file", self.html)
        self.assertIn("GitHub Container Registry", self.html)
        self.assertIn("same build", self.html)
        self.assertIn("Compose 2.17", self.html)

    def test_remote_paths_work_from_a_fresh_pairing(self):
        checks = (self.site / "docs/checks.html").read_text()
        for text in ("check_targets", "192.0.2.33/32", "TCP", "server only", "heartbeat"):
            self.assertIn(text, checks)
        remote = (self.site / "docs/remote-telemetry.html").read_text()
        self.assertIn("experimental", remote.lower())
        self.assertIn("collector.html", remote)
        self.assertNotIn("Assign the enrollment to an inventory site", remote)
        self.assertNotIn("Example listener configuration", remote)

    def test_operator_limits_match_the_supplied_checks_and_router_accounts(self):
        pages = {
            "checks": ("Certificate expiry runs on the TOD server only", "do not run traceroute"),
            "remote-access": ("monitoring account", "TCP 8291", "device or profile", "trusted"),
            "templates": ("Another push is running", "waiting", "Resume 1 remaining"),
        }
        full = (self.site / "llms-full.txt").read_text()
        for slug, expected in pages.items():
            page = (self.site / f"docs/{slug}.html").read_text()
            with self.subTest(topic=slug):
                for source in (page, self.step_text("topic-" + slug), full):
                    for text in expected:
                        self.assertIn(text, source, f"{slug} needs {text}")
        self.assertNotIn("traceroute run on the server", full)

    def test_operators_can_review_prerequisites_and_limits(self):
        pages = {
            "evaluate": ("OpenStreetMap", "RouterOS", "internet", "diagnostics"),
            "licensing": ("Business Source License", "BSL", "locally"),
            "dude-import": ("7.23.7", "64 MiB", "500 devices", "2 MiB"),
            "unifi": ("443", "8443"),
            "traffic-flows": ("FastTrack",),
            "flow-setup": ("FastTrack",),
            "wireguard-services": ("253", "/24"),
            "server-backup": (".env.collector", "collector-grants.conf"),
            "server-restore": ("collector", "grants.html"),
        }
        full = (self.site / "llms-full.txt").read_text()
        for slug, expected in pages.items():
            with self.subTest(page=slug):
                page = (self.site / f"docs/{slug}.html").read_text()
                for phrase in expected:
                    self.assertIn(phrase, page)
                    if not phrase.endswith(".html"):
                        self.assertIn(phrase, full)

    def test_home_shows_how_to_manage_customer_networks(self):
        pitch = self.html.split('<div class="pitch">', 1)[1].split('<div class="example">', 1)[0]
        headline = re.search(r"<h1[^>]*>(.*?)</h1>", pitch).group(1)
        self.assertIn("MikroTik", headline)
        self.assertIn("one console", headline.lower())
        self.assertIn('href="#manual/remote-access"', pitch)
        self.assertIn("WinBox in your browser", pitch)
        self.assertIn('href="#manual/organizations"', pitch)
        for term in ("multi-tenant", "customer", "devices", "credentials", "your own server"):
            self.assertIn(term, pitch.lower())
        self.assertIn("The Other Dude V10", pitch)
        self.assertIn("Harbor Point", self.html)

    def test_browser_winbox_guide_shows_session_and_connection_choices(self):
        topic = self.html.split('id="topic-remote-access"', 1)[1].split("</article>", 1)[0]
        self.assertIn('data-gallery="tour-access"', topic)
        self.assertIn("cannot open WinBox or SSH", self.step_text("router-access"))
        for image in ("tour-access.png", "tour-access-2.png"):
            self.assertIn(f'figures/{image}', topic)
            self.assertTrue((self.site / "figures" / image).is_file())
        for label in ("Remote WinBox", "Harbor-Gateway", "Minimize", "Close session", "SSH"):
            self.assertIn(label, topic)

    def test_evaluation_and_license_decisions_are_available_without_a_call(self):
        pitch = self.html.split('<div class="pitch">', 1)[1].split('<div class="example">', 1)[0]
        self.assertIn('href="#manual/evaluate"', pitch)
        self.assertIn('href="#manual/licensing"', pitch)
        task = (self.site / "docs/evaluate.html").read_text()
        for url in ("licensing", "channels", "incidents", "quickstart", "server-backup"):
            self.assertIn(f'href="{url}.html"', task)
        terms = (self.site / "docs/licensing.html").read_text()
        public = (self.site / "llms-full.txt").read_text()
        for text in ("Which license does my ISP or WISP need?", "300 devices", "five sites", "two named IT"):
            for source in (self.html, terms, public):
                self.assertIn(text, source)
        for text in ("TOD is self-hosted", "spare device", "Linux server", "alert", "recovery"):
            for source in (self.html, task, public):
                self.assertIn(text, source)

    def test_branch_and_managed_customer_are_different_choices(self):
        for slug in ("sites", "organizations", "licensing"):
            text = (self.site / f"docs/{slug}.html").read_text()
            self.assertIn("branch", text, slug)
        orgs = (self.site / "docs/organizations.html").read_text()
        self.assertIn('href="sites.html"', orgs)
        self.assertIn("Owned", orgs)
        self.assertIn("oldest", orgs)
        self.assertIn("MSP", orgs)

    def test_home_names_the_ai_guides_and_opens_the_task_list(self):
        label = "Guides for your AI agent"
        link = f'<a href="agents/index.html">{label}</a>'
        self.assertIn(link, self.html.split("<footer>", 1)[1].split("</footer>", 1)[0])
        self.assertIn(link, (self.site / "docs.html").read_text())
        self.assertIn(f"[{label}](https://theotherdude.net/agents/)", (self.site / "llms.txt").read_text())
        guides = (self.site / "agents/index.html").read_text()
        self.assertIn(f"<h1>{label}</h1>", guides)
        self.assertNotIn("Operator checklists", self.html + guides)
        self.assertNotIn('<details id="install" open', guides)
        self.assertEqual(guides.count("<details "), 16)
        self.assertEqual(guides.count('<a download href="V10/'), 16)

    def test_reader_and_static_pages_start_in_light_mode(self):
        for name in ("index.html", "agents/index.html", "docs.html", "docs/quickstart.html", "404.html"):
            with self.subTest(page=name):
                html = (self.site / name).read_text()
                self.assertNotIn('<html lang="en" class="dark">', html[:200])
                self.assertIn('<meta name="theme-color" content="#f5f5f7">', html[:1500])
                self.assertNotIn("prefers-color-scheme", html)
                self.assertIn("tod-site-appearance", html[:4000])
        self.assertIn('src="figures/overview-light.webp" data-dark="figures/overview-dark.webp"', self.html)
        self.assertIn('src="figures/incident-light.webp" data-dark="figures/incident-dark.webp"', self.html)
        self.assertIn('id="theme" title="Use dark theme"', self.html)
        self.assertIn('id="theme-menu">Use dark theme</button>', self.html)

    def step_text(self, key):
        article = self.html.split(f'<article id="{key}"', 1)[1].split("</article>", 1)[0]
        return " ".join(re.sub(r"<[^>]*>", " ", article).split())

    def test_database_choices_and_limits_are_in_the_installation_step(self):
        step = self.step_text("passwords")
        self.assertIn("memory limit", step)
        for name, size in (("compact", "512 MiB"), ("standard", "1 GiB"), ("large", "2 GiB")):
            self.assertRegex(step, rf"(?i)\b{name}\b.{{0,12}}{size}\b")
        self.assertIn("frequent polling", step.lower())
        self.assertIn("queries", step.lower())
        self.assertIn("Enter", step)

    def test_setup_explains_browser_and_operator_access_where_you_choose_them(self):
        start = self.step_text("build-mode")
        domain = self.step_text("site-name")
        self.assertIn("encrypt browser traffic", start)
        for term in ("certificate for your domain", "isolated lab", "127.0.0.1", "2222",
                     "text dashboard", "only from the TOD server", "browser access"):
            self.assertIn(term, domain, term)
        self.assertIn("You don’t need a certificate for your domain yet.", domain)
        self.assertIn("Caddy can request one when you activate the site.", domain)
        self.assertIn("Saving a draft doesn’t request a certificate.", self.step_text("confirm-install"))
        self.assertNotIn("a local terminal", start)
        self.assertNotIn("keeps the terminal local", self.html)
        for ext in ("srt", "vtt"):
            spoken = " ".join((self.site / f"media/TOD-V10-Install.{ext}").read_text().split())
            with self.subTest(format=ext):
                for line in ("encrypts the connection between your browser and the web server",
                             "You don't need a certificate yet.", "Caddy can request one automatically.",
                             "text dashboard", "from another computer"):
                    self.assertIn(line, spoken, line)
                self.assertNotIn("The web server needs a certificate for your domain.", spoken)
                self.assertNotIn("keeps the terminal local", spoken)

    def test_proxy_selection_distinguishes_the_example(self):
        choice = self.step_text("confirm-install")
        self.assertIn("your web server", choice.lower())
        self.assertIn("example", choice.lower())
        for name in ("Caddy", "nginx", "Apache", "HAProxy", "Traefik", "Skip"):
            self.assertIn(name, choice)
        caddy = self.step_text("caddy-site")
        self.assertIn("Caddy only", caddy)
        self.assertLess(caddy.index("HTTPS"), caddy.index("cat proxy-drafts"))
        self.assertIn("On reload, Caddy can request a certificate for your domain.", caddy)
        self.assertIn("Stop before signing in.", self.step_text("site-check"))

    def test_first_password_step_stays_direct_and_masked(self):
        step = self.step_text("first-password")
        self.assertIn("nano -v .env.prod", step)
        self.assertIn("FIRST_ADMIN_PASSWORD", step)
        self.assertNotRegex(self.html, r"(?i)stop (?:screen )?sharing|private screen only")

    def test_diagnostics_are_explained_before_the_operator_opts_in(self):
        mode = self.step_text("build-mode")
        privacy = self.step_text("topic-evaluate")
        for section in (mode, privacy):
            self.assertIn("telemetry.theotherdude.net", section)
            self.assertIn("setup results", section)
        self.assertIn("Off by default", privacy)
        self.assertIn("Reporting ends with setup", privacy)
        self.assertIn("Send anonymous diagnostics?", mode)

    def test_install_and_maintenance_choices_have_a_path_back(self):
        mode = self.step_text("build-mode")
        for term in ("Recommended", "Customize", "Build from source"):
            self.assertIn(term, mode)
        step = self.step_text("confirm-install") + self.step_text("review-install")
        for term in ("collector", "syslog", "traps", "flows", "Edit", "Cancel", "Activate Caddy"):
            self.assertIn(term, step)
        for term in ("Test HTTPS", "Settings", "This installation"):
            self.assertIn(term, self.step_text("topic-https"))
        self.assertIn("Check services", self.step_text("topic-deployment"))
        self.assertIn("python3 setup.py --collector", self.step_text("topic-collector"))

    def test_collector_choice_explains_the_server_and_router_in_both_media(self):
        install = self.step_text("review-install")
        article = self.html.split('<article id="review-install"', 1)[1].split("</article>", 1)[0]
        self.assertIn('href="#manual/syslog"', article)
        self.assertIn("Send RouterOS logs to TOD", install)
        self.assertIn("refresh broker permissions", install)
        self.assertIn("new test message", install)
        for term in ("private IPv4", "192.0.2.10", "upstream firewall", "UDP 514", "router",
                     "Enter", "polling", "python3 setup.py --collector"):
            self.assertIn(term, install)
        for ext in ("srt", "vtt"):
            track = self.site / f"media/TOD-V10-Install.{ext}"
            spoken = " ".join(track.read_text().split())
            with self.subTest(format=ext):
                actions = ("Answering yes turns on the collector", "private IP address", "your router can reach",
                           "firewall on UDP port 514", "send logs to that same address and port",
                           "press Enter to leave the collector off", "Review your settings")
                for action in actions:
                    self.assertIn(action, spoken)
                positions = [spoken.index(action) for action in actions]
                self.assertEqual(positions, sorted(positions))

    def test_remote_agent_installers_and_manual_builds(self):
        steps = self.step_text("topic-remote-agent")
        for term in ("Windows x64", "Linux", "Download agent.json", "Install and pair", "Connected", "Build from source"):
            self.assertIn(term, steps)
        self.assertLess(steps.index("Windows x64"), steps.index("Generate pairing code"))
        self.assertNotIn("macOS", steps)
        build = self.step_text("topic-agent-build")
        for term in ("cargo test --locked", "cargo build --release --locked", "build_linux.py",
                     "x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl", "x86_64-pc-windows-msvc",
                     "Windows SDK", r".\installer\windows\build.ps1", "TOD-Agent-V10-windows-x64.exe"):
            self.assertIn(term, build)
        self.assertIn('href="#manual/agent-build"', self.html)
        self.assertTrue((self.site / "docs/agent-build.html").is_file())

    def test_prepare_layout_and_device_list_in_browser(self):
        steps = self.step_text("topic-dude-import")
        for term in ("Open Dude export", "Preview maps", "Download layout JSON", "Save import", "64 MiB"):
            self.assertIn(term, steps)
        self.assertLess(steps.index("Open Dude export"), steps.index("Preview maps"))
        self.assertLess(steps.index("Preview maps"), steps.index("Save import"))
        self.assertIn("Open Dude export", self.step_text("topic-dude-monitoring"))

    def test_monitoring_imported_devices_is_distinct_from_importing_a_map(self):
        title = "Monitor devices imported from The Dude"
        self.assertIn(f'<a href="#manual/dude-monitoring">{title}</a>', self.html)
        self.assertIn(f'<h1 tabindex="-1">{title}</h1>', self.html)
        self.assertIn(f"<h1>{title}</h1>", (self.site / "docs/dude-monitoring.html").read_text())
        self.assertIn(f"### {title}", (self.site / "llms-full.txt").read_text())
        self.assertIn('href="#manual/dude-import">Import maps from The Dude</a>', self.html)

    def test_first_sign_in_checks_the_saved_kit_before_confirmation(self):
        setup = self.step_text("enroll")
        for text in ("password", "new browser", "only once", "Remember this device", "Create my Secret Key"):
            self.assertIn(text, setup)
        kit = self.step_text("emergency-kit")
        actions = ["Download PDF", "Save as PDF", "Open the saved PDF", "sign-in address", "full Secret Key",
                   "I Have Saved My Emergency Kit"]
        positions = [kit.index(text) for text in actions]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('data-shot="kit-file"', self.html)
        captions = " ".join((self.site / "media/TOD-V10-Install.vtt").read_text().split())
        for text in ("Secret Key is separate", "open your vault", "shows it only once",
                     "Before you confirm, open the saved copy.", "the full Secret Key."):
            self.assertIn(text, captions)

    def test_winbox_explains_the_visible_line_and_checks_all_three(self):
        paste = self.step_text("paste")
        for text in ("all three commands", "lines with keys", "line 3", "Do not paste"):
            self.assertIn(text, paste)
        self.assertIn("New prompt", self.step_text("last-line"))
        verify = self.step_text("address-check")
        for text in ("wg-portal", "Peers", "198.51.100.20", "51820", "/ip address print"):
            self.assertIn(text, verify)
        for figure in ("win-wg", "win-peers", "address"):
            self.assertIn(f'data-shot="{figure}"', self.html)
        for film in ("Install", "Router"):
            captions = " ".join((self.site / f"media/TOD-V10-{film}.vtt").read_text().split())
            visible = "you only see line three" if film == "Install" else "you see only line three"
            for text in ("One paste sends all three commands", visible, "open WireGuard",
                         "interface name to line one", "Under Peers", "endpoint and port"):
                self.assertIn(text, captions)

    def test_tour_and_https_links_start_before_the_first_spoken_instruction(self):
        data = self.html.split('id="guide">', 1)[1].split("</script>", 1)[0]
        times = json.loads(data)["films"]["full"]["times"]
        track = (self.site / "media/TOD-V10-Install.srt").read_text()
        cues = {}
        for block in track.strip().split("\n\n"):
            _, clock, *words = block.splitlines()
            hour, minute, second = clock.split(" --> ")[0].replace(",", ".").split(":")
            cues[" ".join(words)] = 3600 * int(hour) + 60 * int(minute) + float(second)
        for scene, instruction in (
            ("versions", "Compare backups"),
            ("remote", "Open SSH"),
            ("secure", "Open /api/health"),
            ("password", "Open .env.prod"),
        ):
            with self.subTest(scene=scene):
                start, = [t for words, t in cues.items() if words.startswith(instruction)]
                self.assertLessEqual(times[scene], start)
                self.assertLess(start - times[scene], 0.5)

    def test_caption_files_share_the_same_words_and_timing(self):
        for film in ("Install", "Router"):
            stem = self.site / f"media/TOD-V10-{film}"
            srt = stem.with_suffix(".srt").read_text().strip().split("\n\n")
            header, *vtt = stem.with_suffix(".vtt").read_text().strip().split("\n\n")
            self.assertEqual(header, "WEBVTT")
            self.assertEqual(len(srt), len(vtt))
            self.assertGreater(len(srt), 0)
            for number, (download, track) in enumerate(zip(srt, vtt), 1):
                with self.subTest(film=film, cue=number):
                    index, clock, *words = download.splitlines()
                    timing, *caption = track.splitlines()
                    self.assertEqual(index, str(number))
                    self.assertEqual(clock.replace(",", "."), timing.split(" line:")[0])
                    self.assertTrue(words)
                    self.assertEqual(words, caption)

    def test_folder_uses_downloadable_caption_files(self):
        for film in ("Install", "Router"):
            path = f"media/TOD-V10-{film}.srt"
            self.assertTrue((self.site / path).is_file())
            self.assertIn(f'"subs":"{path}"', self.html)

    def test_deliver_print_and_captioned_media_without_preloading_video(self):
        for book in ("Installation-Guide", "Product-Manual"):
            name = f"TOD-V10-{book}.pdf"
            self.assertIn(name, self.html)
            with (self.site / name).open("rb") as file:
                self.assertEqual(file.read(5), b"%PDF-")
        self.assertEqual(len(re.findall(r"<video\b", self.html)), 1)
        self.assertNotRegex(self.html, r'<(?:video|source|link)\b[^>]*(?:src|href)="[^"]*\.mp4')
        self.assertNotIn("data:video/", self.html)
        for film in ("Install", "Router"):
            for ext in ("mp4", "jpg", "srt", "vtt"):
                self.assertGreater((self.site / f"media/TOD-V10-{film}.{ext}").stat().st_size, 0)

    def test_caption_downloads_match_the_inline_tracks(self):
        tracks = re.findall(r"data:text/(?:plain|vtt);base64,([A-Za-z0-9+/=]+)", self.html)
        files = [p.read_bytes() for p in (self.site / "media").iterdir() if p.suffix in {".srt", ".vtt"}]
        self.assertEqual(len(files), 4)
        self.assertCountEqual([base64.b64decode(track, validate=True) for track in tracks], files)
        for data in files:
            self.assertTrue(data.endswith(b"\n\n"), "Terminate the final cue like every preceding cue")

    def test_offline_assets_have_portable_media_types(self):
        offline = self.site.with_name(self.site.name + ".html")
        with offline.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            types = set(re.findall(rb"data:([^;,]{1,24});base64,", data))
        self.assertEqual(
            types,
            {
                b"image/png",
                b"image/webp",
                b"image/jpeg",
                b"image/svg+xml",
                b"font/woff2",
                b"text/vtt",
                b"text/plain",
            },
        )

    def test_offline_check_rejects_automatic_external_requests(self):
        index = self.site / "index.html"
        self.addCleanup(index.write_text, self.html)
        for markup in (
            '<link rel="stylesheet" href="https://example.invalid/remote.css">',
            '<style>body {background: url("https://example.invalid/remote.png")}</style>',
        ):
            index.write_text(self.html.replace("</head>", markup + "</head>"))
            result = subprocess.run(
                [sys.executable, "-E", "-B", ROOT / "docs/guide/site/tests/web-assets.py", self.site],
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("External asset", result.stderr)

    def test_old_blog_bookmarks_lead_home_without_republishing_posts(self):
        bookmarks = {path.name: path.read_text() for path in (self.site / "blog").glob("*.html")}
        self.assertEqual(len(bookmarks), 23)
        for name in ("index.html", "why-this-exists.html", "v9-12-1.html", "v9-15-4.html"):
            self.assertIn(name, bookmarks)
        self.assertEqual(len(set(bookmarks.values())), 1)
        redirect = bookmarks["index.html"]
        self.assertIn('<meta http-equiv="refresh" content="0;url=../index.html">', redirect)
        self.assertIn('<a href="../index.html">', redirect)
        self.assertNotIn("/blog/", (self.site / "sitemap.xml").read_text())
        self.assertNotIn('http-equiv="refresh"', (self.site / "404.html").read_text())

    def test_no_staging_or_legacy_pages(self):
        self.assertEqual({p.name for p in (self.site / "agents").iterdir()}, {"V10", "index.html"})
        self.assertNotIn("tod10-launch", self.html)
        self.assertLess(len(self.html.encode()), 512 * 1024)
        self.assertEqual((self.site / "CNAME").read_bytes(), (ROOT / "docs/website/CNAME").read_bytes())
        for path in self.site.rglob("*"):
            self.assertFalse(path.is_symlink(), path)
            self.assertNotIn(path.suffix, {".py", ".cjs", ".json", ".zip", ".sh", ".log"}, path)
            self.assertFalse(path.name.startswith("."), path)

    def test_never_merge_into_an_existing_directory(self):
        marker = self.site / "private.txt"
        marker.write_text("untouched")
        self.addCleanup(marker.unlink)
        run = assemble(self.site)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("already exists", run.stderr)
        self.assertEqual(marker.read_text(), "untouched")
        self.assertEqual((self.site / "index.html").read_text(), self.html)


class BuildContract(unittest.TestCase):
    def test_pages_only_uploads_the_checked_folder(self):
        pages = (ROOT / ".github/workflows/pages.yml").read_text()
        self.assertIn("docs/guide/**", pages)
        self.assertIn('python3 scripts/build_website.py --output "$RUNNER_TEMP/tod-v10"', pages)
        self.assertIn("path: ${{ runner.temp }}/tod-v10", pages)
        self.assertNotIn("path: docs/website", pages)
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn("test_website_v10.py", ci)

    def test_rejects_changed_print_inputs_and_missing_media(self):
        import build_website

        original = {"index.html": "first edition", "media/film.mp4": "film", "guide.pdf": "book"}
        for name in original:
            with self.subTest(name=name):
                current = original.copy()
                current[name] = "changed"
                with self.assertRaisesRegex(ValueError, re.escape(name)):
                    build_website.verify_edition(original, current)
                del current[name]
                with self.assertRaisesRegex(ValueError, re.escape(name)):
                    build_website.verify_edition(original, current)


if __name__ == "__main__":
    unittest.main()
