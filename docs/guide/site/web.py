"""Optional static links and plain-text manuals for a self-hosted copy of the website."""

import ast
import html
import json
import re
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

APPEARANCE = Path(__file__).with_name("appearance.js").read_text(encoding="utf-8")
ORIGIN = "https://theotherdude.net/"
ESC = html.escape
AGENT_GUIDES = "Guides for your AI agent"
AGENT_LINK = f'<a href="agents/index.html">{AGENT_GUIDES}</a>'

INSTALL_ON_PAPER = (
    '<p class="on-paper">Get the installation checklist for your AI agent at '
    f'<a href="{ORIGIN}agents/#install">theotherdude.net/agents/#install</a>.</p>'
)

# Preserve published blog bookmarks without copying the retired articles into the manual.
BLOG_BOOKMARKS = (
    "index", "100-simulated-routers", "500-devices-broke-the-api", "free-tier-cap",
    "not-posting-on-reddit", "not-stable-software", "snmp-works",
    "what-you-can-do-today", "why-this-exists",
    "v9-10-0", "v9-11-0", "v9-11-1", "v9-11-2", "v9-12-0", "v9-12-1", "v9-12-2",
    "v9-12-3", "v9-12-4", "v9-13-1", "v9-15-0", "v9-15-2", "v9-15-3", "v9-15-4",
)
BLOG_REDIRECT = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>The Other Dude V10</title>
<meta name="robots" content="noindex">
<script>location.replace(location.protocol === "file:" ? "../index.html" : "../")</script>
<noscript><meta http-equiv="refresh" content="0;url=../index.html"></noscript>
</head><body><a href="../index.html">The Other Dude V10 homepage</a></body></html>
"""

# Fragments published by installed help, the setup tool and earlier operator checklists.
SECTIONS = {
    "api": {"ai-agent-access": "api-keys"},
    "deployment": {
        "backup-and-restore": "server-backup",
        "updating": "install-and-upgrade",
        "monitoring-optional": "system-health",
    },
    "devices": {
        "before-you-add-a-credential-profile": "credentials",
        "save-a-device-login": "credentials",
        "set-up-a-routeros-ssh-key": "credentials",
        "prepare-the-router": "credentials",
        "save-and-assign-the-key": "credentials",
        "replace-or-detach-a-key": "credentials",
    },
    "firmware": {
        "ssh-authentication": "credentials",
        "set-up-an-ssh-key-in-v1001": "credentials",
        "manage-keys-through-the-api": "credentials",
    },
    "dude-import": {"import-a-full-the-dude-database": "dude-import"},
    "user-guide": {
        "first-login": "sign-in",
        "config-editor": "changes",
        "wireless-links": "wireless",
        "reports": "reports",
        "system-health-915": "system-health",
        "fleet-health": "fleet-health",
    },
    "configuration": {
        "adaptive-polling-in-916": "fleet-health",
        "ssh-authentication-and-ports": "credentials",
    },
}
DIRECT = {
    "authentication": "sign-in",
    "rbac": "users",
    "multi-tenancy": "organizations",
    "api-auth": "api-keys",
    "agent-help": "agent-install",
    "guides": "agent-install",
    "system-overview": "user-guide",
    "data-flow": "overview",
    "release-916": "install-and-upgrade",
}


def installed_links(checkout, topics):
    # Read the prior builder's constant only. Never import it or regenerate previous releases.
    tree = ast.parse((checkout / "scripts/build_agent_docs.py").read_text())
    sources = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "ANCHORS" for t in node.targets)
    )
    aliases = {}
    for url, names in sources.items():
        path, _, fragment = url.partition("#")
        slug = Path(path).stem
        for name in names:
            match = DIRECT.get(name, SECTIONS.get(slug, {}).get(fragment, slug))
            if match not in topics:
                raise ValueError(f"Map historical bookmark {name} to a V10 task")
            aliases[name] = match
    return aliases


REPOSITORY = "https://github.com/theotherdude-net/tod"


def release_url(checkout):
    release = (checkout / "RELEASE").read_text().strip()
    return f"{REPOSITORY}/releases/tag/v{release}"


def operator_tasks(checkout):
    """Carry over reviewed access boundaries and task steps from the checked-out operator pack."""
    release = (checkout / "RELEASE").read_text().strip()
    if not re.fullmatch(r"10\.[\w.-]+", release):
        raise ValueError("Review the operator tasks for this release")
    root = checkout / "docs/website/agents" / release
    records = {}
    for source in sorted(root.glob("*.md")):
        slug = source.stem
        raw = source.read_text().strip()
        first, body = raw.split("\n", 1)
        title = first.removeprefix("The Other Dude " + release + " — ")
        if not title or title == first:
            raise ValueError(f"Review operator heading in {slug}")
        if slug == "install":
            # Keep the exact package link beside the V10 checklist. Its commands
            # use the approved tag from that link or from the offline operator.
            link, body = body.split("\n", 1)
            archive = f"tod-{release}.tar.gz"
            if link != f"[Download {archive} and {archive}.sha256]({release_url(checkout)})":
                raise ValueError("Install checklist and source release must match")
        elif slug == "maps":
            body = re.sub(
                r"^1\. Confirm the authorized organization .*?\n2\. Run python3 scripts/dude_export\.py .*?$",
                "1. Confirm the destination organization and trusted export. Read docs/10/dude-import.md. "
                "The organization administrator opens Network → Topology → Discovery & Dude maps → The Dude maps. "
                "Choose Open Dude export to prepare the layout locally. Never transfer the raw export.\n"
                "2. Review the layout data. Only choose Preview maps after the names, addresses and definitions "
                "are approved for that organization. Save import requires separate approval. "
                "Use the documented local converter only when needed.",
                body,
                flags=re.M,
            )
        elif slug == "import":
            body = body.replace(
                "or convert a supported database with scripts/dude_export.py --devices-only.",
                "or use Open Dude export in The Dude import for a supported database.",
            ).replace("2. Build the terminal tool", "2. For CSV only, build the terminal tool")
        elif slug == "upgrade":
            body = body.replace(f"verified v{release} sources", "verified V10 sources")
        elif slug in ("nginx", "caddy", "traefik", "apache", "haproxy"):
            prefix = "https://github.com/theotherdude-net/tod/blob/v" + release + "/"
            example = re.search(re.escape(prefix) + r"(infrastructure/reverse-proxy-examples/\S+)", body)
            if not example or not (checkout / example[1]).is_file():
                raise ValueError(f"Missing local example for {slug}")
            body = body.replace(prefix, "")
        substitutions = {
            "Read docs/9.16/terminal.md": "Read docs/10/terminal.md",
            "Read docs/9.15/README.md for the experimental": "Read docs/10/dude-import.md for the experimental",
            "Read docs/9.15/README.md for the poller route": "Read docs/10/downstream-monitoring.md for the poller route",
            "Network Topology → The Dude maps": "Network → Topology → Discovery & Dude maps → The Dude maps",
            "Open Fleet Health → Capacity forecast": "Open Settings → Fleet health → Capacity forecast",
            "In System Health → Checks & diagnostics": "In Settings → System health → Checks & diagnostics",
            "docs/user-guide.html#system-health-915": "docs/system-health.html",
            "Open Add Device → Add Multiple": "Open Network → Devices → Table → Add Device. In an empty organization, choose Add a device. Select A device by address, choose RouterOS or SNMP and open Add Multiple → The Dude import",
            "via VPN → Downstream monitoring": "via Settings → VPN → Downstream monitoring",
        }
        for old, current in substitutions.items():
            body = body.replace(old, current)
        content = f"The Other Dude V10 · {title}\n{body}\n"
        if "Stay within the authorized scope" not in content:
            raise ValueError(f"Review scope for {slug}")
        records[slug] = (title, content)
    if set(records) != {
        "alerts",
        "apache",
        "backups",
        "caddy",
        "devices",
        "forecast",
        "haproxy",
        "health",
        "import",
        "install",
        "maps",
        "nginx",
        "terminal",
        "traefik",
        "upgrade",
        "wireguard",
    }:
        raise ValueError("Review the operator task inventory")
    return records


class Plain(HTMLParser):
    """Retain visible steps, table boundaries, code and folded help, omitting interactive controls."""

    def __init__(self):
        super().__init__()
        self.out = []
        self.lists = []
        self.note = False
        self.release = ""
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("svg", "button", "nav"):
            self.skip += 1
        if self.skip:
            return
        if tag in ("summary", "h2", "p", "div", "pre", "tr", "figcaption", "aside"):
            self.out.append("\n")
        if tag == "a":
            link = dict(attrs)
            href = link.get("href", "")
            if href.startswith(REPOSITORY + "/releases/tag/") and "data-package" not in link:
                self.release = href
        if tag == "strong" and dict(attrs).get("class") == "note-title":
            self.note = True
        if tag in ("ul", "ol"):
            self.lists.append(0 if tag == "ol" else -1)
        if tag == "li":
            if self.lists[-1] >= 0:
                self.lists[-1] += 1
            self.out.append("\n" + (str(self.lists[-1]) + ". " if self.lists[-1] > 0 else "- "))
        if tag in ("td", "th") and self.out and self.out[-1] != "\n":
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in ("svg", "button", "nav"):
            self.skip -= 1
            return
        if self.skip:
            return
        if tag in ("ul", "ol"):
            self.lists.pop()
        if tag in ("summary", "h2", "p", "pre", "figcaption", "aside", "ol", "ul"):
            self.out.append("\n")
        if tag == "b":
            self.out.append(" ")
        if tag == "a" and self.release:
            self.out.append(f" ({self.release})")
            self.release = ""
        if tag == "strong" and self.note:
            self.out.append(" ")
            self.note = False

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)

    def render(self, markup):
        self.feed(markup)
        self.close()
        return re.sub(r"\n{3,}", "\n\n", "".join(self.out)).strip()


MINIMAL = """
:root{font:100%/1.52 system-ui,sans-serif;color-scheme:light;--paper:#f5f5f7;--text:#171719;--link:#4449a3;--line:#dddde4;--tone:#e9e9ef}
:root.dark{color-scheme:dark;--paper:#0f0f12;--text:#f5f5f7;--link:#a1abff;--line:#333338;--tone:#1c1c20}
body{margin:0 auto;padding:1rem clamp(1rem,5vw,3rem) 5rem;max-width:49rem;background:var(--paper);color:var(--text);overflow-wrap:anywhere}
header{border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:1em;padding-bottom:1em;flex-wrap:wrap}
header a{color:var(--text);font-weight:600}
header button{padding:0}
@media screen{.on-paper{display:none}}
@media print{:root.dark{color-scheme:light;--paper:white;--text:#171719;--link:#4449a3;--line:#dddde4;--tone:#e9e9ef}button,.site-only{display:none!important}.tasks summary{list-style:none;padding:.3em 0}}
a,summary{color:var(--link);text-decoration:none;cursor:pointer}
a:hover{text-decoration:underline}
h1{font-size:clamp(1.875rem,5vw,2.6rem);letter-spacing:-.035em;line-height:1.1}
h2{font-size:1.2rem;margin:1.5rem 0 .5rem}
summary{padding:.6em 0;font-weight:500}
figure{margin:1.5em 0}
img{display:block;width:auto;height:auto;max-width:100%;max-height:60vh;margin:0 auto;border-radius:.7rem}
figcaption{font-size:.93em;margin:.6em 0}
ul,ol{padding-left:1.5em}
li+li{margin-top:.55em}
table{border-collapse:collapse;width:100%;text-align:left}
td,th{padding:.55em;border-bottom:1px solid var(--line)}
pre,.notice,.sample{padding:1em;white-space:pre-wrap;overflow-wrap:anywhere;background:var(--tone);border-radius:.7rem}
pre code{font:1rem/1.48 ui-monospace,monospace}
.related a{display:block;padding:.5rem 0}
details{border-bottom:1px solid var(--line)}
.task-actions{display:flex;align-items:center;flex-wrap:wrap;column-gap:.8rem}
.task-actions a{padding:.6rem 0}
button{border:0;font:inherit;color:var(--link);background:transparent;cursor:pointer;padding:.6rem 1rem}
.hidden{display:none}
"""


def page(title, body, base="", script="", not_found=False):
    noindex = '<meta name="robots" content="noindex">' if not_found else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{ESC(title)} · The Other Dude V10</title>{noindex}
<meta name="theme-color" content="#f5f5f7">
<meta name="color-scheme" content="light">
<script>{APPEARANCE}</script>
<link rel="icon" href="{base}favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="{base}apple-touch-icon.png">
<style>{MINIMAL}</style></head>
<body><header><a href="{base}index.html">The Other Dude V10</a><a href="{base}docs.html">Manual</a><button id="theme" hidden>Use dark theme</button></header>
<main><h1>{ESC(title)}</h1>
{body}</main>
<script>{script}</script></body></html>
"""


def map_script(base, default, links):
    # Only the predefined destination is used, never the text of a URL fragment.
    return f"""const links={json.dumps(links, separators=(",", ":"))}
const key=location.hash.slice(1)
const fragment=Object.prototype.hasOwnProperty.call(links,key)?links[key]:{json.dumps(default)}
location.replace({json.dumps(base + "index.html#")}+fragment)"""


def anchors(keys):
    return "".join(f'<span id="{ESC(key)}" hidden></span>' for key in keys)


def fallback(markup):
    out = re.sub(r"<svg\b[^>]*>.*?</svg>", "", markup, flags=re.S)
    out = re.sub(r'<button [^>]*class="[^"]*\bcopy\b[^"]*"[^>]*>.*?</button>', "", out, flags=re.S)
    out = re.sub(r"<button\b[^>]*>(.*?)</button>", r"\1", out, flags=re.S)
    out = re.sub(r' data-dark="[^"]+"', "", out)
    out = out.replace('src="figures/', 'src="../figures/')
    out = re.sub(r'href="#manual/([a-z0-9-]+)"', r'href="\1.html"', out)
    out = re.sub(r'href="#(paste|review-block|install)"', r'href="../index.html#\1"', out)
    return out


TASK_SCRIPT = """
const details=[...document.querySelectorAll('details')]
function showTask() {
  const active=details.find(d=>d.id===location.hash.slice(1))
  if(active) {active.open=true;active.scrollIntoView()}
}
showTask()
addEventListener('hashchange',showTask)
for(const d of details) {
  const b=document.createElement('button')
  b.textContent='Copy checklist'
  b.type='button'
  const source=d.querySelector('code')
  b.onclick=async()=>{
    try {await navigator.clipboard.writeText(source.textContent);b.textContent='Copied'}
    catch {
      const range=document.createRange(),selection=getSelection()
      range.selectNodeContents(source)
      selection.removeAllRanges()
      selection.addRange(range)
      b.textContent='Selected. Use Copy.'
    }
  }
  const link=d.querySelector('a')
  if(location.protocol==='file:'){
    // Browsers may open a neighboring file as text instead of downloading it.
    link.download=d.id+'.md'
    link.addEventListener('click',()=>{
      link.href=URL.createObjectURL(new Blob([source.textContent],{type:'text/markdown;charset=utf-8'}))
    },{once:true})
  }
  link.after(b)
}
"""


def write_web(checkout, target, tasks, steps, validate):
    root = checkout / "docs/website"
    output = {}
    for item in ("robots.txt", "CNAME", "favicon.svg", "apple-touch-icon.png"):
        output[item] = (root / item).read_bytes()
    if output["CNAME"].decode().strip() != "theotherdude.net":
        raise ValueError("Verify the public address before assembling the optional web folder")
    docs = installed_links(checkout, tasks)
    links = {name: "manual/" + route for name, route in docs.items()}
    menu = defaultdict(list)
    urls = ["", "docs.html", "agents/"]
    short = [
        "# The Other Dude V10",
        "- [Manual](" + ORIGIN + "docs.html)",
        "- [Installation](" + ORIGIN + "index.html#install)",
        f"- [{AGENT_GUIDES}]({ORIGIN}agents/)",
        "- [Complete text](" + ORIGIN + "llms-full.txt)",
    ]
    plain = ["# The Other Dude V10", "## Installation"]
    for uid, title, markup in steps:
        plain.extend(["### " + title, ORIGIN + "index.html#" + uid, Plain().render(markup)])
    plain.append("## Product manual")
    for uid, (title, category, content) in tasks.items():
        route = "docs/" + uid + ".html"
        urls.append(route)
        sections = {k: "manual/" + v for k, v in SECTIONS.get(uid, {}).items()}
        if any(key.split("/")[-1] not in tasks for key in sections.values()):
            raise ValueError(f"Unknown V10 topic in {route}")
        if uid == "agent-install":
            sections["install"] = "manual/agent-install"
        extra = (
            '<p class="site-only"><a href="../agents/index.html#install">Installation guide for your AI agent</a></p>'
            if uid in ("agent-install", "quickstart")
            else ""
        )
        label = "<p>Experimental companion</p>" if uid == "local-agent" else ""
        output[route] = page(
            title,
            anchors(sections) + label + fallback(content) + extra,
            "../",
            map_script("../", "manual/" + uid, sections),
        )
        menu[category].append(f'<li><a href="{route}">{ESC(title)}</a></li>')
        short.append(f"- [{title}]({ORIGIN}{route})")
        plain.extend(["### " + title, ORIGIN + route, Plain().render(content.replace(INSTALL_ON_PAPER, ""))])
    output["docs.html"] = page(
        "V10 manual",
        anchors(docs)
        + f'<p><a href="index.html#install">Installation guide</a> · {AGENT_LINK}</p>'
        + "".join(f"<h2>{ESC(group)}</h2><ul>{''.join(rows)}</ul>" for group, rows in menu.items()),
        script=map_script("", "manual", links),
    )
    prompts = operator_tasks(checkout)
    operator = [
        f'<p class="on-paper">Find these checklists at <a href="{ORIGIN}agents/">theotherdude.net/agents/</a>.</p>',
        '<p class="site-only">Choose a task and review the V10 checklist. Copy it into your agent’s chat or download it as a Markdown file.</p>',
        '<p class="site-only"><a href="../docs/agent-install.html">Prepare a fresh installation</a></p>',
        '<div class="tasks">',
    ]
    sequence = (
        "install",
        "upgrade",
        "health",
        "backups",
        "devices",
        "maps",
        "import",
        "wireguard",
        "alerts",
        "forecast",
        "terminal",
        "caddy",
        "nginx",
        "apache",
        "haproxy",
        "traefik",
    )
    for slug in sequence:
        title, prompt = prompts[slug]
        name = f"V10/{slug}.md"
        output["agents/" + name] = prompt
        release = (
            f'<a href="{ESC(release_url(checkout))}">Release files on GitHub</a>'
            if slug == "install" else ""
        )
        operator.append(
            f'<details id="{slug}"><summary>{ESC(title)}</summary>'
            f'<div class="site-only"><div class="task-actions"><a download href="{name}">Download checklist</a>{release}</div>'
            f'<pre><code id="{slug}-prompt">{ESC(prompt)}</code></pre></div></details>'
        )
        short.append(f"- [{title}]({ORIGIN}agents/{name})")
    operator.append("</div>")
    output["agents/index.html"] = page(AGENT_GUIDES, "".join(operator), "../", TASK_SCRIPT)
    output["llms.txt"] = "\n".join(short) + "\n"
    output["llms-full.txt"] = "\n\n".join(plain) + "\n"
    for slug in BLOG_BOOKMARKS:
        output[f"blog/{slug}.html"] = BLOG_REDIRECT
    output["404.html"] = page(
        "Page not found",
        '<p>Choose a topic in the <a href="docs.html">V10 manual</a> or open the '
        '<a href="index.html#install">installation guide</a>.</p>',
        script="""if(location.protocol!=='file:')for(const item of document.querySelectorAll('a,link'))item.href='/'+item.getAttribute('href')""",
        not_found=True,
    )
    output["sitemap.xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"<url><loc>{ORIGIN}{p}</loc></url>\n" for p in urls)
        + "</urlset>\n"
    )
    for rel, value in output.items():
        if isinstance(value, str):
            validate(value)
        path = target / rel
        if not path.resolve().is_relative_to(target.resolve()):
            raise ValueError(f"Check destination {rel}")
    for rel, value in output.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode("utf-8"))
    print(len(tasks), "task URLs,", len(docs), "old bookmarks,", len(prompts), "AI agent guides")
    return set(output)
