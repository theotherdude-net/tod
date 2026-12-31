"""Check the final local V10 installation PDF without following any links."""

from collections import Counter
import hashlib
from pathlib import Path
import json
import re
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET

from PIL import Image
import pypdf


def read(file):
    return json.loads(Path(file).read_text(encoding="utf-8"))


def normalize(s):
    return "".join(unicodedata.normalize("NFKC", s).split())


def source_text(value):
    return normalize(value.replace("**", "").replace(chr(96), ""))


def strings(blocks):
    for b in blocks:
        kind = b["type"]
        for field in ("title", "text", "label", "caption"):
            if field in b:
                yield "command" if kind == "code" and field == "text" else kind, b[field]
        for field in ("items", "lines"):
            for item in b.get(field, []):
                yield kind, item
        yield from strings(b.get("blocks", []))


pdf = Path(sys.argv[1])
spec = read("print/qa/plan.json")
layout = read("print/qa/layout.json")
guide = read("install.json")
timeline = read("media/full.json")
sources = [t for ch in guide["chapters"] for t in ch["steps"]]
sheets = spec["sheets"]
n = len(sheets) + 1
assert not layout["faults"]
assert len(sources) == len(spec["steps"]) == 34
assert len(spec["chapters"]) == 9
assert len(spec["figures"]) == 53
assert len({f["key"] for f in spec["figures"]}) == 53
assert len(layout["fits"]) == n
assert min(c["size"] for p in layout["fits"] for c in p["codes"]) >= 9.75


def run(tool, *args):
    return subprocess.check_output([tool, *args], encoding="utf-8")


raw = run("pdftotext", "-raw", pdf, "-")
pages = raw.rstrip().split("\f")
assert len(pages) == n, (len(pages), n)
assert not re.search(
    r"(?i)\brc[.\s_-]*\d+|\brelease candidate|\/Users\/|\.phase0\/|localhost:\d+|file:\/\/|\ufffd|\u25a1", raw
)
pdf_bytes = pdf.read_bytes()
assert b"/Users/" not in pdf_bytes and b".phase0/" not in pdf_bytes
assert b"/JavaScript" not in pdf_bytes and b"/Launch" not in pdf_bytes
doc = pypdf.PdfReader(pdf)
info = run("pdfinfo", pdf)
assert doc.metadata.title == "The Other Dude V10 · Installation guide"
assert re.search(r"^Tagged:\s+yes$", info, re.M)
assert re.search(r"^JavaScript:\s+no$", info, re.M)
assert re.search(r"^Page size:\s+612 x 792 pts", info, re.M)
assert len(doc.pages) == n
font_lines = run("pdffonts", pdf).splitlines()[2:]
assert all(re.search(r"\byes\s+yes\s+yes\b", item) for item in font_lines)
assert any("IBMPlexSans" in x for x in font_lines)
assert any("IBMPlexMono" in x for x in font_lines)

# Check each linked task, chapter, continuation and destination against the rendered PDF.
dest = {
    str(key).lstrip("/"): doc.get_destination_page_number(obj) + 1
    for key, obj in doc.named_destinations.items()
}
expected = {"sheet-index": 1, **{"sheet-" + s["id"]: s["page"] for s in sheets}}
assert dest == expected
poppler_dest = {
    m[2]: int(m[1])
    for m in re.finditer(r'^\s*(\d+)\s+\[.+?\]\s+"([^"]+)"', run("pdfinfo", "-dests", pdf), re.M)
}
assert dest == poppler_dest
internal = external = 0
for i, (page, fit) in enumerate(zip(doc.pages, layout["fits"]), 1):
    assert int(page.mediabox.width) == 612 and int(page.mediabox.height) == 792
    links = []
    for ref in page.get("/Annots", []):
        item = ref.get_object()
        assert item["/Subtype"] == "/Link"
        x1, y1, x2, y2 = item["/Rect"]
        assert 0 <= x1 < x2 <= 612 and 0 <= y1 < y2 <= 792
        if "/Dest" in item:
            target = str(item["/Dest"]).lstrip("/")
            assert target in dest, (i, target)
            links.append("#" + target)
            internal += 1
        else:
            assert item["/A"]["/S"] == "/URI"
            url = item["/A"]["/URI"]
            assert url.startswith("https://")
            links.append(url)
            external += 1
    assert Counter(links) == Counter(t["href"] for t in fit["controls"]), ("link count", i)
    if i > 1:
        assert "#sheet-index" in links, ("return link", i)
    if i < n:
        assert "#sheet-" + sheets[i - 1]["id"] in links, ("continuation link", i)
    assert normalize("The Other Dude V10") in normalize(pages[i - 1])
    assert re.search(r"\b" + str(i) + r"\s*$", pages[i - 1]), ("page number", i)
assert len(spec["links"]) == external
assert internal + external == layout["anchors"]
assert len(doc.outline) == 1 + 2 * len(spec["chapters"])
assert doc.outline[0].title == "Installation guide"
assert doc.get_destination_page_number(doc.outline[0]) == 0
for i, ch in enumerate(spec["chapters"]):
    group, children = doc.outline[2 * i + 1 : 2 * i + 3]
    assert group.title == ch["title"]
    assert doc.get_destination_page_number(group) + 1 == dest["sheet-" + ch["start"]]
    expected_tasks = [
        (s["title"], s["page"]) for s in sheets if spec["steps"][s["step"] - 1]["chapter"] == ch["title"]
    ]
    assert [(t.title, doc.get_destination_page_number(t) + 1) for t in children] == expected_tasks
    assert normalize(ch["title"] + ch["time"]) in normalize(pages[0])

# Compare the actual extracted text with every task, note, caption, option and command.
texts = 0
code_lines = 0
for source, step in zip(sources, spec["steps"]):
    key = step["id"]
    assert key == source["id"]
    pg = dest["sheet-" + key]
    toc_row = str(step["n"]) + step["title"] + str(pg)
    assert normalize(toc_row) in normalize(pages[0]), ("contents", key)
    time = int(timeline["times"][source["scene"]])
    clock = str(time // 60) + ":" + str(time % 60).zfill(2)
    assert step["time"] == clock
    relevant = [s for s in sheets if s["step"] == step["n"]]
    text = "\n".join(pages[s["page"] - 1] for s in relevant)
    for s in relevant:
        sheet_text = normalize(pages[s["page"] - 1])
        for label in [s["title"], "Step " + str(step["n"]), step["context"], "Video " + clock]:
            assert normalize(label) in sheet_text, ("task header", key, s["page"])
    for kind, string in strings(source["blocks"]):
        texts += 1
        assert source_text(string) in normalize(text), ("missing content", key, kind, texts)
        if kind == "command":
            for line in string.splitlines():
                code_lines += 1
                assert line.strip() in text, ("wrapped command", key, code_lines)
assert "Exampleonly·Useyourowncommands" in normalize(raw)
assert "RouterOS" in raw and "WinBox" in raw and "WireGuard" in raw

# Check for text outside page gutters and blank pages using Poppler's PDF coordinates.
bbox = ET.fromstring(run("pdftotext", "-bbox", pdf, "-"))
page_nodes = bbox.findall(".//{*}page")
assert len(page_nodes) == n
words = 0
for i, node in enumerate(page_nodes, 1):
    tokens = node.findall(".//{*}word")
    assert len(tokens) > 15, ("near-empty page", i)
    words += len(tokens)
    for token in tokens:
        x0, y0, x1, y1 = (float(token.get(k)) for k in ("xMin", "yMin", "xMax", "yMax"))
        assert x0 >= 43 and x1 <= 569 and y0 >= 23 and y1 <= 771, ("gutter", i, x0, y0, x1, y1)

# Match every embedded screenshot by original dimensions, physical page and RGB pixels.
# No file is converted or edited. The PNGs have opaque alpha which the PDF can omit.
image_lines = run("pdfimages", "-list", pdf)
images = []
for line in image_lines.splitlines()[2:]:
    cells = line.split()
    if len(cells) >= 15 and cells[2] == "image":
        images.append(tuple(int(cells[j]) for j in (0, 3, 4, 12, 13)))
expected_images = Counter((fig["page"], fig["w"], fig["h"]) for fig in spec["figures"])
assert Counter(row[:3] for row in images) == expected_images
minimum_ppi = min(min(row[-2:]) for row in images)
assert minimum_ppi >= 120, minimum_ppi
checked_images = 0
for i, page in enumerate(doc.pages, 1):
    expected_figs = [f for f in spec["figures"] if f["page"] == i]
    embedded = [pic.image for pic in page.images]
    assert len(embedded) == len(expected_figs), ("figure count", i)
    for fig in expected_figs:
        name = fig["key"]
        assert source_text(fig["caption"]) in normalize(pages[i - 1]), ("detached caption", i, name)
        with Image.open(Path("images") / (name + ".png")) as original:
            src = original.tobytes()
            assert original.mode in ("RGB", "RGBA")
            stride = len(original.mode)
            if stride == 4:
                assert set(src[3::4]) == {255}
            for j, picture in enumerate(embedded):
                if picture.size != original.size or picture.mode != "RGB":
                    continue
                pixels = picture.tobytes()
                if all(src[c::stride] == pixels[c::3] for c in range(3)):
                    checked_images += 1
                    embedded.pop(j)
                    break
            else:
                raise ValueError(f"Figure differs from {name} on page {i}")
report = dict(
    pages=n,
    tasks=len(sources),
    chapters=len(guide["chapters"]),
    source_texts=texts,
    figures=checked_images,
    command_lines=code_lines,
    minimum_ppi=minimum_ppi,
    embedded_fonts=len(font_lines),
    words=words,
    internal_links=internal,
    external_links=external,
    destinations=len(dest),
    outline_items=len(sheets) + len(spec["chapters"]) + 1,
    bytes=len(pdf_bytes),
    sha256=hashlib.sha256(pdf_bytes).hexdigest(),
)
Path("print/qa/verification.json").write_text(json.dumps(report, indent=2) + "\n")
print(
    f"Checked {n} pages, {texts} source strings, {checked_images} lossless figures at {minimum_ppi}+ ppi, "
    f"{internal} internal links, {external} reference links, {report['outline_items']} bookmarks."
)
