"""Build the V10 website and manual from local, reviewed assets. No network or app calls."""

import argparse
import base64
import html
import json
import re
import shutil
import struct
from pathlib import Path
from urllib.parse import urlsplit

from downloads import destination
from web import AGENT_LINK, APPEARANCE, INSTALL_ON_PAPER, REPOSITORY, operator_tasks, write_web

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CHECKOUT = ROOT.parents[1]
UI = CHECKOUT / "frontend/src"
DOCS = CHECKOUT / "docs"
ID = re.compile(r"[a-z0-9][a-z0-9_-]*")
ESC = html.escape


def read(path):
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError(f"Empty file: {path}")
    return text


def reader_script():
    # Drop indentation and full-line comments only. Keep newlines for JS statement boundaries.
    # If the reader acquires any multiline strings, preserve the source verbatim.
    script = read(HERE / "site.js")
    if "`" in script or "\\\n" in script:
        return script
    return re.sub(r"^[ \t]*(?:// .*)?", "", script, flags=re.M)


def js(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")


def identifier(value):
    if not ID.fullmatch(value):
        raise ValueError(f"Invalid identifier {value}")
    return value


def text(s):
    escaped = ESC(s)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)


def icon(name):
    # Keep repeated icons small in the offline reader. Only identifiers can be unquoted.
    return f'<svg aria-hidden=true class=icon><use href=#ic-{identifier(name)} /></svg>'


def safe_link(url):
    if url.startswith("#") or urlsplit(url).scheme in ("https", "mailto"):
        return ESC(url)
    raise ValueError(f"Unsupported link: {url}")


MEDIA = {"full": "TOD-V10-Install", "router": "TOD-V10-Router"}
# A minimal Linux image may have no MIME database. Keep data URLs identical on every host.
EMBED_TYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".srt": "text/plain",
    ".svg": "image/svg+xml",
    ".vtt": "text/vtt",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
}


def media_source(key, ext):
    return ROOT / "media" / f"{key}.{ext}"


def asset_bytes(path):
    data = path.read_bytes()
    if len(data) != path.stat().st_size:
        raise ValueError(f"Incomplete asset {path}")
    if path.suffix in {".srt", ".vtt"}:
        # Each delivered cue ends with a blank line, including the last one.
        return data.rstrip(b"\n") + b"\n\n"
    return data


def asset(name, inline=None, *, source=None):
    rel = Path(name)
    path = source or ROOT / rel
    if rel.parent == Path("media"):
        key = rel.stem
        path = media_source(key, rel.suffix[1:])
        name = f"media/{MEDIA[key]}{rel.suffix}"
    if not EMBED and rel.parent != Path("."):
        ASSETS[name] = path
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Missing asset {path}")
    if not (EMBED if inline is None else inline):
        return name
    mime = EMBED_TYPES[rel.suffix]
    return f"data:{mime};base64,{base64.b64encode(asset_bytes(path)).decode()}"


def illustration(name, alt, source=None):
    """Use explicit dimensions so on-demand loading never moves the text below the image."""
    path = source or ROOT / name
    with path.open("rb") as file:
        header = file.read(24)
    if len(header) != 24 or not header.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Invalid PNG {path.name}")
    width, height = struct.unpack(">II", header[16:24])
    return (
        f'<img src="{asset(name, source=source)}" width="{width}" height="{height}" '
        f'loading="lazy" decoding="async" alt="{ESC(alt)}">'
    )


def style():
    # Same palettes, native UI stack and font files as the running V10 build.
    css = read(UI / "index.css")
    faces = re.findall(r"@font-face\s*\{[^}]+\}", css)
    if len(faces) < 5:
        raise ValueError("Missing V10 font declarations")
    fonts = "\n".join(f for f in faces if "IBM Plex" in f)
    fonts = re.sub(r"\./assets/(fonts/[\w.-]+)", lambda m: asset(m[1], source=UI / "assets" / m[1]), fonts)
    for family in ("Mono", "Sans"):
        name = f"fonts/IBM-Plex-{family}-LICENSE.txt"
        ASSETS[name] = UI / "assets" / name
    ui_font = re.search(r"--font-ui:[^;]+;", css)[0]
    return (
        re.sub(r"/\*.*?\*/", "", read(UI / "palette.css"), flags=re.S)
        + f"\n:root {{ {ui_font} }}\n"
        + fonts
        + "\n"
        + re.sub(r"^/\* .*? \*/$|^[ \t]+", "", read(HERE / "site.css"), flags=re.M)
    )


def build_blocks(blocks):
    out = []
    for block in blocks:
        kind = block["type"]
        value = block.get("text", "")
        if kind == "p":
            out.append("<p>" + text(value) + "</p>")
        elif kind in ("steps", "bullets"):
            tag = "ol" if kind == "steps" else "ul"
            items = [text(item) for item in block["items"]]
            if args.public_release and "publicFirst" in block:
                items[0] = inline(block["publicFirst"])
            out.append(f"<{tag}>" + "".join(f"<li>{item}</li>" for item in items) + f"</{tag}>")
        elif kind == "link":
            url = safe_link(block["url"])
            external = ' target="_blank" rel="noreferrer noopener"' if not url.startswith("#") else ""
            out.append(
                f'<p><a href="{url}"{external}>{text(value)}{icon("external") if external else ""}</a></p>'
            )
        elif kind in ("check", "warning", "note"):
            title = block.get("title")
            label = f'<strong class="note-title">{text(title)}</strong>' if title else ""
            sr = {"check": "What to look for", "warning": "Warning", "note": "Note"}[kind]
            out.append(
                f'<aside class="notice {kind}" aria-label="{sr}">{icon(kind)}'
                f"<div>{label}{text(value)}</div></aside>"
            )
        elif kind == "details":
            body = build_blocks(block["blocks"])
            phone = " data-phone" if block.get("phoneOpen") else ""
            out.append(
                f"<details{phone}><summary>{text(block['title'])}</summary>"
                f'<div class="detail">{body}</div></details>'
            )
        elif kind == "code":
            button = ""
            if block.get("copy") is True:
                if re.search(r"(?:private|preshared)-key=|/interface wireguard|/ip address add", value, re.I):
                    raise ValueError("Router sample commands must stay inert")
                button = f'<button class="copy control js">{icon("copy")}<span>Copy</span></button>'
            out.append(
                f'<div class="snippet"><div class="cap"><span>{text(block["label"])}</span>{button}</div>'
                f"<pre><code>{ESC(value)}</code></pre></div>"
            )
        elif kind == "commands":
            lines = "".join(f"<li><code>{ESC(line)}</code></li>" for line in block["lines"])
            out.append(
                f'<div class="sample"><div class="cap">{icon("warning")}Example only · Use your own commands</div>'
                f"<ol>{lines}</ol></div>"
            )
        elif kind == "image":
            key = identifier(block["key"])
            img = illustration(f"images/{key}.png", block["alt"])
            out.append(
                f'<figure data-shot="{key}"><button class="shot" aria-label="Enlarge screenshot">'
                f"{img}</button>"
                f"<figcaption>{text(block['caption'])}</figcaption></figure>"
            )
        else:
            raise ValueError(f"Unrecognized block {kind}")
    return "\n".join(out)


def movies():
    data = {}
    for film in MEDIA:
        tl = json.loads(read(ROOT / "media" / f"{film}.json"))
        data[film] = {
            "name": MEDIA[film],
            "duration": tl["duration"],
            "times": tl["times"],
            "captions": asset(f"media/{film}.vtt", True),
            "subs": asset(f"media/{film}.srt"),
            "localSubs": None if EMBED else asset(f"media/{film}.srt", True),
            "poster": asset(f"media/{film}.jpg"),
            "src": None if EMBED else asset(f"media/{film}.mp4"),
        }
    return data


def themed(name, alt, lead=False):
    """Two V10 captures of the same fixture with the same viewport."""

    def src(theme):
        filename = f"{name}-{theme}.webp"
        return asset(f"figures/{filename}", source=DOCS / "website/assets" / filename)

    policy = 'loading="eager" fetchpriority="high"' if lead else 'loading="lazy" decoding="async"'
    return (
        f'<img class="example-screen" alt="{ESC(alt)}" width="1440" height="900" {policy}'
        f' src="{src("light")}" data-dark="{src("dark")}">'
    )


def pricing():
    # Prices come from the same labelled records as the V10 operator manual.
    rows = re.findall(r"\| (.*?) \| (.*?) \|", read(DOCS / "10/licensing.md").split("## MSP plans")[0])
    if len(rows) != 6 or rows[1] != ("---", "---"):
        raise ValueError("Review changed pricing data")
    return "".join(f'<tr><th scope="row">{ESC(k)}</th><td>{ESC(v)}</td></tr>' for k, v in rows[2:])


def routes():
    sections = re.split(r"^## ([\w:-]+)\n", read(DOCS / "10/api-key-routes.md"), flags=re.M)
    out = []
    for group, body in zip(sections[1::2], sections[2::2]):
        items = re.findall(r"^- `([A-Z]+) (/api/[^`]+)`$", body, flags=re.M)
        if not items:
            raise ValueError(f"No API methods in {group}")
        section = "".join(f"<li><b>{method}</b><code>{ESC(url)}</code></li>" for method, url in items)
        out.append(
            f'<details class="routes"><summary><code>{group}</code><span>{len(items)}</span></summary><ul>{section}</ul></details>'
        )
    if len(out) != 10:
        raise ValueError("Review changed API groups")
    return "".join(out)


def figure(kind):
    captures = {
        "tour-access": "Open WinBox inside TOD.",
        "dude-import": "Prepare your export before sending the layout to TOD.",
        "remote-agent": "Enroll and verify a poller at a remote site.",
        "https": "Manually test the installation’s HTTPS address.",
        "dude-monitoring": "Review imported devices before adding them to the fleet.",
        "phone": "Use your signed-in computer to approve a sign-in on your own phone.",
        "unifi": "Choose how TOD reaches your UniFi controller.",
        "unifi-devices": "Select the devices to show under Network.",
        "collector": "Check the collector in Connected services.",
        "sender": "Match the observed sender with a device in this organization.",
        "source-health": "Check the last event and any dropped records.",
        "syslog": "Set up a remote logging action for TOD.",
        "traps": "Check the SNMP trap destination and version.",
        "logs-and-traps": "Filter stored messages by source and time.",
        "traffic-flows": "Choose an exporter and review its coverage.",
        "flow-setup": "Choose a traffic flow target.",
        "alerts": "Choose what the rule watches and who gets notified.",
        "alert-inbox": "Use Acknowledge to show who has seen the alert.",
        "channels": "Choose how TOD delivers the test message.",
        "maintenance": "Check the devices and times before saving the window.",
    }
    if kind in captures:
        folder = HERE / "captures"
        captions = json.loads(read(folder / "captions.json"))
        files = [
            p for p in folder.glob(f"{kind}*.png") if re.fullmatch(re.escape(kind) + r"(?:-[0-9]+)?", p.stem)
        ]
        if not files:
            return ""

        def key(p):
            return int(p.stem.rsplit("-", 1)[-1]) if p.stem != kind else 1

        out = [f'<div class="walkthrough" data-gallery="{kind}">']
        for path in sorted(files, key=key):
            label = captions.get(path.stem, captions.get(path.name, captures[kind]))
            alt = ESC(label)
            img = illustration("figures/" + path.name, label, path)
            out.append(
                f'<figure><button class="shot" aria-label="Enlarge screenshot. {alt}">{img}{icon("enlarge")}</button>'
                f"<figcaption>{alt}</figcaption></figure>"
            )
        return "".join(out) + "</div>"
    names = {
        "initial": ("overview", "Sample fleet with six alerts at Harbor Point."),
        "incident": ("incident", "Six alerts grouped in a single incident at Harbor Point."),
        "traffic": ("tour-devices", "Pier Switch last reported at 15:25. The gap shows when readings stopped."),
        "compare": ("tour-difference", "Two RouterOS exports side by side with edited lines highlighted."),
    }
    source, alt = names[kind]
    if source in ("incident", "overview"):
        image = themed(source, alt)
    else:
        image = illustration("figures/" + source + ".png", alt, HERE / "captures" / (source + ".png"))
    return (
        f'<figure><button class="shot" aria-label="Enlarge screenshot. {ESC(alt)}">{image}</button>'
        f"<figcaption>Example network · {alt}</figcaption></figure>"
    )


def router_examples(kind):
    # Take the exact RouterOS examples from the current V10 generator. No shell or router is invoked.
    code = read(UI / "lib/routerSetup.ts")
    examples = re.findall(r"[\x60'](/(?:system logging|snmp|ip traffic-flow)[^\x60'\n]*)[\x60']", code)
    if len(examples) != 5 or kind not in {"syslog", "traps", "flow-setup"}:
        raise ValueError("Check the V10 RouterOS example templates")
    topics = re.search(r"\.\.\.\[([a-z' ,]+)\]\.map", code)
    if not topics:
        raise ValueError("No RouterOS logging topic list")
    action, rule, trap, flow, target = examples
    records = {
        "syslog": [action] + [rule.replace("\x24{t}", t) for t in re.findall(r"'([a-z]+)'", topics[1])],
        "traps": [trap],
        "flow-setup": [flow, target],
    }
    values = [
        s.replace("\x24{address}", "192.0.2.10").replace("\x24{port}", "514" if kind == "syslog" else "2055")
        for s in records[kind]
    ]
    if any("$" in x for x in values):
        raise ValueError("Unknown sample variable")
    rows = "".join(f"<li><code>{ESC(x)}</code></li>" for x in values)
    return f'<div class="sample"><div class="cap">{icon("warning")}Example only · Collector 192.0.2.10</div><ol>{rows}</ol></div>'


def inline(s):
    def link(match):
        title, url = match.groups()
        if args.public_release and url.startswith("release:"):
            return f'<a {destination(url.removeprefix("release:"))}>{title}</a>'
        external = ' target="_blank" rel="noreferrer noopener"' if url.startswith("https:") else ""
        return f'<a href="{safe_link(html.unescape(url))}"{external}>{title}</a>'

    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, text(s))


def handbook_body(lines, uid):
    # The concise source allows only headings, lists, details, tables and selected references.
    out = []
    group, folded = "", None
    steps = []

    def close_detail():
        nonlocal folded
        if not folded:
            return
        start, number = folded
        out.append("</div></details>")
        if number:
            # A +2 disclosure belongs directly under action 2, even when JavaScript is off.
            if number > len(steps):
                raise ValueError(f"{uid} has no action {number}")
            index = steps[number - 1]
            original = out[index].removesuffix("</li>")
            out[index] = original + "\n" + "\n".join(out[start:]) + "</li>"
            del out[start:]
        folded = None

    def close():
        nonlocal group
        if group:
            out.append(f"</{group}>" if group != "table" else "</tbody></table></div>")
            group = ""

    source = iter(lines)
    for line in source:
        line = line.strip()
        if line.startswith("%public "):
            fallback = next(source, "").strip()
            if not fallback or fallback.startswith("%public "):
                raise ValueError(f"Missing offline text in {uid}")
            line = line.removeprefix("%public ") if args.public_release else fallback
        key = line.partition(" ")[0]
        tag = {"-": "ul", "1.": "ol", "|": "table", ">": "pre"}.get(key, "")
        if tag != group:
            close()
        if not line:
            continue
        if key == ">" and line == ">" and group == "pre":
            out.append("")
            continue
        under = re.fullmatch(r"\+(\+?)([1-9]?)", key)
        if under:
            key = "+"
            line = "+ " + line.partition(" ")[2]
        if key in ("###", "+", "!end", "@"):
            close_detail()
        if tag:
            content = line.partition(" ")[2]
            if tag == "pre":
                if not group:
                    out.append('<pre class="example-code">')
                out.append(ESC(content))
            elif tag == "table":
                cells = content.rstrip("|").split("|")
                if not group:
                    out.append(
                        '<div class="table"><table><thead><tr>'
                        + "".join(f'<th scope="col">{inline(c.strip())}</th>' for c in cells)
                        + "</tr></thead><tbody>"
                    )
                else:
                    out.append("<tr>" + "".join(f"<td>{inline(c.strip())}</td>" for c in cells) + "</tr>")
            else:
                if not group:
                    out.append(f"<{tag}>")
                if tag == "ol" and not folded:
                    steps.append(len(out))
                out.append(f"<li>{inline(content)}</li>")
            group = tag
        elif key == "###":
            out.append(f"<h2>{inline(line[4:])}</h2>")
        elif key == "+":
            folded = len(out), int(under[2] or 0)
            phone = " data-phone" if under[1] else ""
            out.append(f'<details{phone}><summary>{inline(line[2:])}</summary><div class="detail">')
        elif key == "!end":
            continue
        elif key == "!":
            out.append(f'<aside class="notice warning">{icon("warning")}<div>{inline(line[2:])}</div></aside>')
        elif key == "=":
            out.append(f'<aside class="notice check">{icon("check")}<div>{inline(line[2:])}</div></aside>')
        elif key == "%":
            out.append(figure(line[2:]))
        elif key == "@commands" and uid == line.split()[1]:
            out.append(router_examples(uid))
        elif key == "@api" and uid == "api-key-routes":
            out.append(routes())
        elif key == "@install-checklist" and uid == "agent-install":
            prompt = operator_tasks(CHECKOUT)["install"][1].strip()
            code = build_blocks([dict(type="code", label="V10 install checklist", copy=True, text=prompt)])
            label = inline(line.partition(" ")[2])
            out.append(
                f'<details class="site-only"><summary>{label}</summary><div class="detail">{code}</div></details>'
            )
            out.append(INSTALL_ON_PAPER)
        elif key == "@prices" and uid == "licensing":
            out.append(
                f'<div class="table"><table><thead><tr><th scope="col">Networks</th><th scope="col">License and price (USD)</th></tr></thead><tbody>{pricing()}</tbody></table></div>'
            )
        elif key == "@":
            links = "".join(
                f'<a href="#manual/{identifier(x)}">{ESC(TITLES[x])}{icon("right")}</a>'
                for x in line.split()[1:]
            )
            out.append(f'<nav class="related" aria-label="Related topics"><h2>Related topics</h2>{links}</nav>')
        elif key.startswith("#") or key.startswith("@"):
            raise ValueError(f"Unknown manual record {line}")
        else:
            out.append("<p>" + inline(line) + "</p>")
    close()
    close_detail()
    return "\n".join(out)


def manual():
    # The same ordered tasks drive the place selector, sidebar, search and printed contents.
    pages = {}
    for group in re.split(r"^# ", read(HERE / "manual.txt"), flags=re.M)[1:]:
        topics = re.split(r"^## ", group, flags=re.M)[1:]
        for page in topics:
            first, *body = page.strip().splitlines()
            uid, title = first.split(" | ", 1)
            if identifier(uid) in TITLES:
                raise ValueError(f"Repeated topic {uid}")
            TITLES[uid] = title
            pages[uid] = body
    original = {p.stem for p in (DOCS / "website/docs").glob("*.html")}
    if missing := original - set(TITLES):
        raise ValueError(f"Missing manual topics {missing}")
    labels, index, nav, articles = [], [], [], []
    done = set()
    for name, sections in json.loads(read(HERE / "navigation.json")).items():
        place = identifier(name.lower().replace(" ", "-"))
        panels, side = [], []
        for category, ids in sections.items():
            block, menu = [], []
            for uid in ids:
                if uid in done:
                    raise ValueError(f"Repeated task {uid}")
                if uid not in pages:
                    raise ValueError(f"Missing article for {uid}")
                done.add(uid)
                title = ESC(TITLES[uid])
                ref = f"#manual/{uid}"
                menu.append(f'<a href="{ref}">{title}</a>')
                block.append(f'<a href="{ref}"><span>{title}</span>{icon("right")}</a>')
                content = handbook_body(pages[uid], uid)
                if args.web_aliases:
                    WEB_TASKS[uid] = (TITLES[uid], name, content)
                    if uid == "agent-install":
                        content += f'<p class="site-only">{AGENT_LINK}</p>'
                context = ESC(name) if name == category else f"{ESC(name)} {icon('right')} {ESC(category)}"
                articles.append(
                    f'<article id="topic-{uid}" data-ref="{uid}" data-place="{place}" data-group="{ESC(name)}" data-section="{ESC(category)}">'
                    f'<p class="context" id="manual/{uid}">{context}</p><h1 tabindex="-1">{title}</h1><div class="prose">{content}</div></article>'
                )
            if block:
                panels.append(f"<section><h3>{ESC(category)}</h3>{''.join(block)}</section>")
                side.append(
                    f'<details name="parts-{place}"><summary>{ESC(category)}</summary>{"".join(menu)}</details>'
                    if sum(len(row) for row in sections.values()) > 6
                    else ("" if name == category else f"<h3>{ESC(category)}</h3>") + "".join(menu)
                )
        if not panels:
            continue
        labels.append(f'<button data-shelf="{place}">{ESC(name)}</button>')
        index.append(
            f'<div class="groups" data-shelf-id="{place}" aria-label="{ESC(name)}">{"".join(panels)}</div>'
        )
        nav.append(
            f'<details name="places"><summary>{ESC(name)}</summary>{"".join(side)}</details>'
        )
    if unused := set(TITLES) - done:
        raise ValueError(f"Tasks absent from navigation {unused}")
    tabs = f'<div class="chooser js" role="group" aria-label="Browse by section">{"".join(labels)}</div>'
    return tabs + "\n".join(index), "\n".join(nav), "\n".join(articles)


def install(lesson, films):
    rows, seen, chapters, pages = [], set(), [], []
    stepids = {s["id"] for group in lesson["chapters"] for s in group["steps"]}
    for c in lesson["chapters"]:
        cid = identifier(c["id"])
        if cid in seen or not c["steps"]:
            raise ValueError(f"Empty or repeated chapter {cid}")
        seen.add(cid)
        chapters.append(f'<a href="#{cid}" data-chapter="{cid}">{ESC(c["title"])}</a>')
        for i, item in enumerate(c["steps"]):
            anchor = f' id="{cid}"' if not i and cid not in stepids else ""
            uid, scene = identifier(item["id"]), identifier(item["scene"])
            if uid in seen or scene not in films["full"]["times"]:
                raise ValueError(f"Invalid step {uid}/{scene}")
            seen.add(uid)
            title, context = item["title"], item["context"]
            rows.append(dict(id=uid, title=title, group=cid, chapter=c["title"], scene=scene))
            shots = build_blocks(b for b in item["blocks"] if b["type"] == "image")
            content = build_blocks(b for b in item["blocks"] if b["type"] != "image")
            if not shots:
                raise ValueError(f"No figure for {uid}")
            if args.web_aliases:
                WEB_STEPS.append((uid, title, content + shots))
            pages.append(
                f'<article id="{uid}" data-step="{len(rows)}">'
                f'<p class="context"{anchor}>{ESC(context)}</p><h1 tabindex="-1">{ESC(title)}</h1>'
                f'<div class="prose">{content}</div><div class="figures">{shots}</div></article>'
            )
    for key, film in films.items():
        stamps = [film["times"][s["scene"]] for s in rows if s["scene"] in film["times"]]
        if (
            not stamps
            or len(set(stamps)) != len(stamps)
            or stamps != sorted(stamps)
            or stamps[-1] >= film["duration"]
        ):
            raise ValueError(f"Review {key} timestamps")
    return rows, "".join(chapters), "\n".join(pages)


def render():
    films = movies()
    guide = json.loads(read(ROOT / "install.json"))
    steps, chapters, lessons = install(guide, films)
    entries, nav, topics = manual()
    marks = re.findall(r"<path [^>]+/>", read(UI / "components/brand/RugLogo.tsx"))
    if len(marks) != 2:
        raise ValueError("Missing mark")
    mark = "".join(marks).replace("strokeWidth", "stroke-width")
    clips = [
        (k, t)
        for k, t in [
            ("incident", "Work through an incident"),
            ("versions", "Compare two backups"),
            ("remote", "Open WinBox or SSH"),
        ]
        if k in films["full"]["times"]
    ]
    notices = ""
    if EMBED:
        notices = "".join(
            f'<script type="text/plain" id="license-{family}">\n{read(UI / "assets/fonts" / f"IBM-Plex-{family}-LICENSE.txt")}\n</script>'
            for family in ("Mono", "Sans")
        )
    values = dict(
        MARK=mark,
        CSS=style() + (read(HERE / "downloads.css") if args.public_release else ""),
        APPEARANCE=APPEARANCE,
        NOTICES=notices,
        SITE=reader_script(),
        DATA=js(
            dict(
                steps=steps,
                films=films,
                pdf=args.pdf.name if args.pdf else "",
                manualPdf=args.manual_pdf.name if args.manual_pdf else "",
                clips=clips,
            )
        ),
        CHAPTERS=chapters,
        STEPS=lessons,
        CONTENTS=entries,
        OUTLINE=nav,
        TOPICS=topics,
        FLEET=themed(
            "overview", "An example network with six active alerts and 30 devices online out of 36.", True
        ),
        FAVICON=asset("favicon.svg", not args.public_release, source=DOCS / "website/favicon.svg"),
        TOUCH=asset("apple-touch-icon.png", not args.public_release, source=DOCS / "website/apple-touch-icon.png"),
        INCIDENT=themed("incident", "One incident groups all six alerts behind Harbor Gateway."),
        GITHUB=f'<a href="{REPOSITORY}">GitHub</a>' if args.public_release else "",
        DOWNLOAD=(
            f'<a class="primary action" {destination("archive")}>{icon("download")}Download V10</a>'
            if args.public_release else ""
        ),
        SETUP="secondary" if args.public_release else "primary",
        PLAY=(
            'class="flat js play" aria-label="Watch setup"'
            if args.public_release else 'class="action secondary js play"'
        ),
        WATCH="<span>Watch<span> setup</span></span>" if args.public_release else "Watch setup",
        AGENTS=AGENT_LINK if args.web_aliases else "",
        START=steps[0]["id"],
        ROUTER=next(s["id"] for s in steps if s["scene"] in films["router"]["times"]),
    )
    markup = re.sub(r"@@([A-Z]+)@@", lambda m: values[m[1]], read(HERE / "shell.html"))
    reject_build_labels(markup)
    for film in MEDIA:
        for ext in ("vtt", "srt"):
            reject_build_labels(read(media_source(film, ext)))
    print(
        len(steps),
        "steps,",
        len(TITLES),
        "topics,",
        len(guide["chapters"]),
        "installation chapters,",
        markup.count("<figure data-shot="),
        "lesson images",
    )
    return markup


def reject_build_labels(data):
    data = re.sub(r"data:[\w/+-]+;base64,[\w/+=]+", "", data)
    for pattern in [
        r"(?i)\brc[.\s_-]*\d+",
        r"(?i)release candidate",
        r"(?i)\b10\.0\.0[-.]",
        r"(?i)localhost:",
        r"/Users/",
        r"\.phase0/",
    ]:
        if match := re.search(pattern, data):
            raise ValueError(
                f"Remove build-specific content near {data[max(match.start() - 40, 0) : match.end() + 40]}"
            )


def build(dest, doc):
    # Media is never requested on initial load. A standalone file unpacks each item on demand.
    dest.parent.mkdir(parents=True, exist_ok=True)
    if args.copy_assets:
        for rel, src in ASSETS.items():
            target = dest.parent / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.resolve() != src.resolve():
                if target.resolve().parent.parent != dest.resolve().parent:
                    raise ValueError(f"Destination outside this site: {rel}")
                if src.suffix in {".srt", ".vtt"}:
                    target.write_bytes(asset_bytes(src))
                else:
                    shutil.copyfile(src, target)
    with dest.open("w", encoding="utf-8") as stream:
        stream.write(doc)
        if EMBED:
            items = [("payload-" + k, media_source(k, "mp4")) for k in ("full", "router")]
            if args.pdf:
                items.append(("payload-pdf", args.pdf))
            if args.manual_pdf:
                items.append(("payload-manual", args.manual_pdf))
            for id_, src in items:
                stream.write(f'<script id="{id_}" type="application/octet-stream">')
                with src.open("rb") as f:
                    while chunk := f.read(3 * 262144):
                        stream.write(base64.b64encode(chunk).decode("ascii"))
                stream.write("</script>\n")
        stream.write("</body></html>\n")
    print(dest.name, dest.stat().st_size, "bytes")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument("--embed", action="store_true")
    p.add_argument("--pdf", type=Path)
    p.add_argument("--manual-pdf", type=Path)
    p.add_argument("--copy-assets", action="store_true", help="Copy only linked assets with V10 filenames")
    p.add_argument(
        "--web-aliases",
        action="store_true",
        help="Add static website, help links and AI agent guides to a folder build",
    )
    p.add_argument(
        "--manifest", type=Path, help="Write the exact sorted package filename list as JSON outside the package"
    )
    p.add_argument("--public-release", action="store_true", help="Prepare the public website download links")
    args = p.parse_args()
    if args.public_release and not args.web_aliases:
        p.error("--public-release requires --web-aliases")
    EMBED, TITLES, ASSETS = args.embed, {}, {}
    WEB_TASKS, WEB_STEPS = {}, []
    if args.web_aliases and (EMBED or args.output.name != "index.html"):
        p.error("--web-aliases is for the folder edition index.html")
    if args.manifest and args.manifest.resolve() == args.output.resolve():
        p.error("Use a separate path for the package list")
    if args.copy_assets and EMBED:
        p.error("--copy-assets belongs to the folder build")
    for book in (args.pdf, args.manual_pdf):
        if not book:
            continue
        if not EMBED and book.resolve().parent != args.output.resolve().parent:
            p.error(f"Keep {book.name} beside index.html")
        if not re.fullmatch(r"[\w.-]+\.pdf", book.name):
            p.error(f"Expected a PDF filename, got {book.name}")
        with book.open("rb") as f:
            if f.read(5) != b"%PDF-":
                p.error(f"Missing print edition: {book.name}")
    build(args.output, render())
    paths = {args.output.name}
    if not EMBED:
        paths.update(ASSETS)
        paths.update(book.name for book in (args.pdf, args.manual_pdf) if book)
    if args.web_aliases:
        paths.update(write_web(CHECKOUT, args.output.parent, WEB_TASKS, WEB_STEPS, reject_build_labels))
    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps(sorted(paths), indent=2) + "\n", encoding="utf-8")
