"""Check the built website: links, privacy, headings and the Markdown renderer."""

from html.parser import HTMLParser
import re
import unittest
from urllib.parse import unquote, urlsplit

import build_agent_docs as build
from markdown_html import Page

SITE = build.SITE
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Document(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids, self.links, self.loads, self.images, self.headings, self.open, self.errors = [], [], [], [], [], [], []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag not in VOID:
            self.open.append(tag)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a":
            self.links.append(attrs["href"])
        if "src" in attrs or tag == "link" and attrs.get("rel") != "canonical":
            self.loads.append(attrs.get("src") or attrs["href"])
        if tag == "img":
            self.images.append(attrs)
        if re.fullmatch("h[1-6]", tag):
            self.headings.append(int(tag[1]))

    def handle_startendtag(self, tag, attrs):
        """SVG shapes close themselves."""

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.errors.append(f"</{tag}> at {self.getpos()}")


class Website(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {
            p.relative_to(SITE).as_posix(): Document(p.read_text()) for p in SITE.rglob("*.html")
        }

    def test_internal_links_and_files_exist(self):
        for name, page in self.pages.items():
            for href in page.links + page.loads:
                url = urlsplit(href)
                if url.scheme or url.netloc:
                    continue
                path = unquote(url.path)
                base = SITE if path.startswith("/") else (SITE / name).parent
                target = (base / path.lstrip("/")).resolve() if path else SITE / name
                if target.is_dir():
                    target /= "index.html"
                with self.subTest(page=name, href=href):
                    self.assertTrue(target.is_file())
                    if url.fragment and target.suffix == ".html":
                        self.assertIn(unquote(url.fragment), self.pages[target.relative_to(SITE.resolve()).as_posix()].ids)

    def test_home_video_waits_for_a_click(self):
        home = self.pages["index.html"]
        movie = "assets/tod10-launch.mp4"
        self.assertEqual(home.links.count(movie), 2)
        self.assertNotIn(movie, home.loads)
        self.assertIn("assets/tod10-launch.webp", home.loads)
        self.assertNotIn("autoplay", (SITE / "index.html").read_text())

    def test_video_stays_in_the_poster_frame(self):
        html = (SITE / "index.html").read_text()
        frame = html.split('<div class="demo-frame">', 1)[1].split("</div>", 1)[0]
        self.assertIn('class="demo"', frame)
        self.assertIn('<video id="demo"', frame)
        self.assertNotIn("location.href", (SITE / "demo.js").read_text())

    def test_pages_load_only_local_files(self):
        for name, page in self.pages.items():
            for source in page.loads:
                self.assertFalse(urlsplit(source).netloc, f"{name} loads {source}")
        for file in [*SITE.glob("*.css"), *SITE.glob("*.js")]:
            self.assertNotRegex(file.read_text(), r"https?://|sendBeacon|fetch\(")

    def test_markup_is_balanced_and_headings_are_ordered(self):
        for name, page in self.pages.items():
            with self.subTest(page=name):
                self.assertEqual((page.errors, page.open), ([], []))
                self.assertEqual(len(page.ids), len(set(page.ids)))
                self.assertEqual(page.headings.count(1), 1)
                self.assertEqual(page.headings[0], 1)
                for image in page.images:
                    self.assertTrue(image.get("alt") and image.get("width") and image.get("height"))

    def test_no_markup_is_shown_as_text(self):
        """A list item or tag that the renderer missed would appear literally."""
        for file in (SITE / "docs").glob("*.html"):
            text = re.sub(r"<(pre|code)\b.*?</\1>", "", file.read_text(), flags=re.S)
            with self.subTest(page=file.name):
                self.assertNotRegex(text, r"&lt;/?[a-z]+[ &]|\*\*|```|\]\(|\n(?:\d+[.)]|[-*+]) \S")

    def test_agent_install_prompt_matches_download(self):
        from html import unescape

        html = (SITE / "agents/index.html").read_text()
        prompt = re.search(r'<code id="install-prompt">(.*?)</code>', html, re.S)
        self.assertIsNotNone(prompt)
        self.assertEqual(unescape(prompt[1]).strip(), (SITE / f"agents/{build.VERSION}/install.md").read_text().strip())
        self.assertIn("../agents/#install", self.pages["docs/quickstart.html"].links)
        self.assertIn("agents/#install", self.pages["index.html"].links)

    def test_companion_is_in_manual(self):
        self.assertIn("docs/local-agent.html", self.pages["docs.html"].links)
        self.assertIn("Experimental", (SITE / "docs/local-agent.html").read_text())

    def test_install_and_upgrade_tasks_use_current_release(self):
        install = build.prompt("install")
        self.assertIn("https://github.com/theotherdude-net/tod", install)
        self.assertIn("--build-mode source", install)
        self.assertIn("SHA-256", install)
        self.assertIn("schema 086", build.prompt("upgrade"))
        self.assertIn("through schema 087 before starting", build.prompt("upgrade"))
        self.assertIn("Licensing and pricing in TOD 10", (SITE / "docs/licensing.html").read_text())

    def test_install_command_matches_the_version(self):
        base = (build.ROOT / "VERSION").read_text().strip()
        version = (build.ROOT / "RELEASE").read_text().strip()
        self.assertRegex(version, rf"^{re.escape(base)}(?:-rc\.[1-9][0-9]*)?$")
        for name in ("index.html", "docs/quickstart.html", "docs/deployment.html"):
            found = re.findall(r"git clone --branch v(\S+)", (SITE / name).read_text())
            self.assertTrue(found, name)
            self.assertEqual(set(found), {version}, name)

    def test_dark_palette_works_without_scripts(self):
        palette = (SITE / "palette.css").read_text()
        system = (SITE / "palette-system.css").read_text()
        dark = dict(re.findall(r"(--tod-[\w-]+): ([^;]+);", palette[palette.index(":root.dark") :]))
        self.assertTrue(dark)
        self.assertEqual(dark, dict(re.findall(r"(--tod-[\w-]+): ([^;]+);", system)))
        self.assertIn("prefers-color-scheme: dark", system)
        for name in self.pages:
            self.assertIn("palette-system.css", (SITE / name).read_text(), name)

    def test_older_versions_still_find_their_anchors(self):
        """Installed copies and earlier agent tasks link to docs.html#anchor."""
        ids = set(self.pages["docs.html"].ids)
        root = build.ROOT
        files = [*SITE.glob("agents/*/*.md"), root / "setup.py", *root.glob("frontend/src/components/**/*.tsx")]
        used = {a for f in files for a in re.findall(r"theotherdude\.net/docs\.html#([\w-]+)", f.read_text())}
        self.assertTrue(used)
        self.assertEqual(used - ids, set())

    def test_broken_link_stops_the_build(self):
        manual = build.Manual()
        for href in ("missing.md", "devices.md#no-such-heading"):
            with self.assertRaises(ValueError):
                manual.resolve("docs/10/alerts.md", href)


class Markdown(unittest.TestCase):
    def html(self, text):
        return Page(text).html

    def test_text_is_escaped(self):
        self.assertEqual(self.html("a <script> & `<b>`"), "<p>a &lt;script&gt; &amp; <code>&lt;b&gt;</code></p>")
        self.assertIn('href="x&quot;y"', self.html('[a](x"y)'))

    def test_inline(self):
        self.assertEqual(
            self.html("**Open `a*b`** and *c* in snake_case_name"),
            "<p><strong>Open <code>a*b</code></strong> and <em>c</em> in snake_case_name</p>",
        )

    def test_long_code_wraps_after_separators(self):
        self.assertEqual(self.html("`/api/tenants/{tenant_id}`"), "<p><code>/api/<wbr>tenants/<wbr>{tenant_<wbr>id}</code></p>")
        self.assertEqual(self.html("`192.0.2.0/24:2055`"), "<p><code>192.0.2.0/24:2055</code></p>")
        self.assertEqual(self.html("`APP_NAME`"), "<p><code>APP_NAME</code></p>")

    def test_list_keeps_nested_blocks(self):
        html = self.html("1. one\n\n   | a | b |\n   | --- | ---: |\n   | x\\|y | 2 |\n\n2. two\n   ```sh\n   ls\n     -a\n   ```\n3. three")
        self.assertEqual(html.count("<ol"), 1)
        self.assertEqual(html.count("<li>"), 3)
        self.assertIn("<td>x|y</td>", html)
        self.assertIn("<code><span>ls\n</span><span>  -a\n</span></code>", html)

    def test_anchor_tag_is_kept_and_not_shown(self):
        page = Page('text\n\n<a id="old-name"></a>\n\n## New')
        self.assertIn('<span id="old-name"></span>', page.html)
        self.assertNotIn("&lt;a", page.html)
        self.assertEqual([a for _, a, _ in page.headings], ["old-name", "new"])

    def test_anchors_follow_github(self):
        page = Page("# A\n## Checks & `x_y` (9.15)\n## Same\n## Same")
        self.assertEqual([a for _, a, _ in page.headings], ["a", "checks--x_y-915", "same", "same-1"])


if __name__ == "__main__":
    unittest.main()
