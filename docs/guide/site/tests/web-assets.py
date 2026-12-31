"""Compare the generated, local V10 website to current navigation and installed help links."""

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, unquote
import html
import re
import json
import sys
import xml.etree.ElementTree as ET

site = Path(sys.argv[1]).resolve()
here = Path(__file__).resolve().parents[1]
checkout = here.parents[2]
legacy = checkout / "docs/website"
topics = [
    k
    for group in json.loads((here / "navigation.json").read_text()).values()
    for keys in group.values()
    for k in keys
]
assert (site / "docs.html").is_file(), "Install and operator help links need an index page."
assert {p.stem for p in (site / "docs").glob("*.html")} == set(topics)
vpn = (site / "docs/wireguard-services.html").read_text()
assert 'href="../index.html#review-block"' in vpn and 'href="../index.html#paste"' not in vpn
assert "A device by address" in vpn and "monitoring login" in vpn and "Next" in vpn
for key in ("devices", "dude-monitoring", "unifi", "wireguard-services"):
    assert "Table → Add Device" in (site / "docs" / (key + ".html")).read_text(), key
assert "Table → Add Device" in (site / "agents/V10/import.md").read_text()
assert {p.stem for p in (legacy / "docs").glob("*.html")} <= set(topics)
for name in ["robots.txt", "apple-touch-icon.png", "favicon.svg", "CNAME"]:
    assert (site / name).read_bytes() == (legacy / name).read_bytes()


class Page(HTMLParser):
    def __init__(self, file):
        super().__init__()
        self.targets = set()
        self.links = []
        self.name = file.name
        self.in_style = False
        self.feed(file.read_text())
        self.close()

    def asset(self, value):
        url = urlsplit(value)
        assert not url.netloc and url.scheme in ("", "data"), f"External asset in {self.name}"
        self.links.append(value)

    def check_css(self, text):
        assert not re.search(r"@import\b", text, re.I), f"External asset import in {self.name}"
        for source in re.findall(r"""url\(\s*['"]?([^'")\s]+)""", text, re.I):
            self.asset(source)

    def handle_data(self, data):
        if self.in_style:
            self.check_css(data)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if key := a.get("id"):
            assert key not in self.targets, (self.name, key)
            self.targets.add(key)
        if tag == "img" and a.get("src"):
            assert all(a.get(k) for k in ("width", "height", "alt")), self.name
        if tag == "style":
            self.in_style = True
        if a.get("style"):
            self.check_css(a["style"])
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "link" and a.get("href"):
            self.asset(a["href"])
        for key in ("src", "data-light", "data-dark", "poster"):
            if a.get(key):
                self.asset(a[key])
        for candidate in a.get("srcset", "").split(","):
            if candidate.strip():
                self.asset(candidate.split()[0])


pages = {p: Page(p) for p in site.rglob("*.html")}
n = 0
for path, p in pages.items():
    for href in p.links:
        url = urlsplit(href)
        if url.scheme:
            assert url.scheme in {"mailto", "https", "data"}, url.scheme
            continue
        assert not url.netloc
        directory = site if url.path.startswith("/") else path.parent
        target = (directory / unquote(url.path).lstrip("/")).resolve() if url.path else path
        assert not target.is_dir(), (path, href, "folder links fail on file URLs")
        assert target.is_relative_to(site) and target.is_file(), (path, href)
        if target.suffix == ".html" and url.fragment:
            assert unquote(url.fragment) in pages[target].targets, (path, href)
        n += 1

old = [*legacy.glob("agents/*/*.md"), checkout / "setup.py", *checkout.glob("frontend/src/components/**/*.tsx")]
anchors = {a for f in old for a in re.findall(r"theotherdude\.net/docs\.html#([\w-]+)", f.read_text())}
assert anchors
# Older checklists linked directly to these sections. Keep their bookmarks valid
# even though the source distribution now ships only the current checklists.
anchors.update({
    "ai-agent-access", "capacity-forecast", "deployment", "device-management",
    "downstream-monitoring", "dude-import", "dude-maps", "monitoring",
    "optional-monitoring", "quickstart", "terminal-tools", "updating-tod",
    "upgrade-readiness", "web-server",
})
assert not anchors - pages[site / "docs.html"].targets
for topic, section in (
    ("api", "ai-agent-access"),
    ("deployment", "backup-and-restore"),
    ("deployment", "updating"),
    ("dude-import", "import-a-full-the-dude-database"),
    ("user-guide", "system-health-915"),
):
    assert section in pages[site / f"docs/{topic}.html"].targets, (topic, section)
for f in old:
    links = re.findall(r"theotherdude\.net/(docs/[\w-]+\.html)#([\w-]+)", f.read_text())
    for path, anchor in links:
        assert anchor in pages[site / path].targets, (path, anchor)
version = (checkout / "RELEASE").read_text().strip()
names = {p.name for p in (legacy / "agents" / version).glob("*.md")}
assert {p.name for p in (site / "agents/V10").glob("*.md")} == names
index = (site / "agents/index.html").read_text()
prompt = re.search(r'<code id="install-prompt">(.*?)</code>', index, re.S)
assert prompt and html.unescape(prompt[1]).strip() == (site / "agents/V10/install.md").read_text().strip()
assert "schema 086" in (site / "agents/V10/upgrade.md").read_text()
assert "through schema 087 before starting" in (site / "agents/V10/upgrade.md").read_text()
for item in (site / "agents/V10").glob("*.md"):
    text = item.read_text()
    assert "The Other Dude V10" in text and "authorized scope" in text and "Never reveal" in text, item.name
    for x in re.findall(r"https://theotherdude\.net/([^ \n]+)", text):
        url = urlsplit(x)
        target = site / url.path
        if target.is_dir():
            target = target / "index.html"
        assert target.is_file(), (item, x)
        if url.fragment:
            assert url.fragment in pages[target].targets, (item, x)
for p in site.rglob("*"):
    if p.suffix in [".md", ".html", ".txt", ".xml", ".srt", ".vtt"]:
        t = p.read_text()
        t = re.sub(r"data:[\w/+-]+;base64,[\w/+=]+", "", t)
        m = re.search(
            r"\brc[.\s_-]*\d+|release candidate|\b10\.0\.0|\.phase0/|/Users/|vV10\b|--branch v10\b", t, re.I
        )
        assert not m, (p, m.group())
all_text = (site / "llms-full.txt").read_text()
for slug in topics:
    assert "docs/" + slug + ".html" in all_text, slug
assert len(re.findall(r"/api/tenants/", all_text)) >= 148
locs = [x.text for x in ET.parse(site / "sitemap.xml").findall(".//{*}loc")]
assert len(set(locs)) == len(locs) == len(topics) + 3
for loc in locs:
    assert loc.startswith("https://theotherdude.net/")
    target = site / urlsplit(loc).path.lstrip("/")
    assert target.is_file() or (target / "index.html").is_file(), loc
print(
    "Verified",
    len(pages),
    "pages,",
    n,
    "internal links,",
    len(anchors),
    "installed anchors,",
    len(names),
    "operator tasks and",
    len(locs),
    "sitemap URLs",
)
