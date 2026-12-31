"""Check the actual exported product PDF, including each internal destination."""

from collections import Counter
from pathlib import Path
import json
import os
import re
import sys

from pypdf import PdfReader

HERE = Path(__file__).resolve().parents[1]
PDF = Path(sys.argv[1])
SHEETS = Path(os.environ.get("V10_PRINT_QA", HERE / "qa")) / "leaves.json"
CHECKOUT = HERE.parents[2]
ROUTES = CHECKOUT / "docs/10/api-key-routes.md"
NAV = json.loads((HERE / "navigation.json").read_text())
SLOTS = [slug for sections in NAV.values() for ids in sections.values() for slug in ids]
SCOPES = re.findall(r"^- `([A-Z]+) (/api/[^`]+)`$", ROUTES.read_text(), flags=re.M)
BAD = re.compile(r"\bRC[-.\s_]*\d+|release candidate|10\.0\.0|/Users/|file:|\.phase0/", re.I)

reader = PdfReader(PDF)
assert not reader.is_encrypted
assert reader.metadata.title == "The Other Dude V10 · Product manual"
layout = json.loads(SHEETS.read_text())
assert len(layout) == len(reader.pages)
assert all(not item["over"] and item["spill"] <= 0 for item in layout)
names = reader.named_destinations
all_named = [k for sheet in layout for k in [sheet["id"], *sheet.get("paired", [])]]
assert len(names) == len(all_named), (len(names), len(all_named))
for i, entry in enumerate(layout):
    for topic in [entry["id"], *entry.get("paired", [])]:
        key = "/" + topic
        assert reader.get_destination_page_number(names[key]) == i, (i, key)
    if "continued" in entry["format"]:
        assert entry["remaining"] <= 500, (i, entry["id"], "orphaned continuation")

counts = Counter()
contents = set()
fragments = []
external = set()
for i, page in enumerate(reader.pages, 1):
    text = page.extract_text()
    assert "V10" in text and not BAD.search(text), (i, text[:100])
    fragments.append(re.sub(r"\s+", "", text))
    for ref in page.get("/Annots", []):
        link = ref.get_object()
        assert link["/Subtype"] == "/Link"
        x, y, right, top = map(float, link["/Rect"])
        assert 0 <= x < right <= 612.5 and 0 <= y < top <= 792.5, (i, link["/Rect"])
        if "/Dest" in link:
            target = link["/Dest"]
            assert target in names, (i, target)
            counts["internal"] += 1
            if i in (2, 3):
                contents.add(target)
        else:
            action = link["/A"]
            address = str(action.get("/URI", ""))
            assert address.startswith(("https://", "mailto:")) and not BAD.search(address), (i, address)
            external.add((i, address))
            counts["external"] += 1

missing = {"/sheet-" + key for key in SLOTS} - contents
assert not missing, missing
joined = "\n".join(fragments)
install = reader.get_destination_page_number(names["/sheet-agent-install"])
for phrase in ("PrepareTheOtherDudeV10ontheapproved", "Reviewandcopytheinstallationchecklist", "V10installchecklist"):
    assert phrase not in joined, ("online-only prompt on paper", phrase)
for phrase in ("administratoremail", "EmergencyKit", "CheckreadinessandHTTPS", "theotherdude.net/agents/#install"):
    assert phrase in fragments[install], (install + 1, phrase)
assert (install + 1, "https://theotherdude.net/agents/#install") in external
# The companion book is printed separately. Check its paper reference against this edition.
guide = PdfReader(PDF.with_name("TOD-V10-Installation-Guide.pdf"))
syslog_page = reader.get_destination_page_number(names["/sheet-syslog"]) + 1
reference = f"Send RouterOS logs to TOD, page {syslog_page}"
assert any(reference in " ".join(p.extract_text().split()) for p in guide.pages), reference
pilot = reader.get_destination_page_number(names["/sheet-evaluate"])
assert pilot < 6 and "sparedevice" in fragments[pilot] and "Linuxserver" in fragments[pilot]
pricing = reader.get_destination_page_number(names["/sheet-licensing"])
for phrase in ("WhichlicensedoesmyISPorWISPneed?", "300devices", "fivesites", "twonamedIT"):
    assert phrase in fragments[pricing], phrase
absent = [(m, p) for m, p in SCOPES if m + p not in joined]
assert not absent, absent[:3]
print(
    f"Verified {len(layout)} pages, {len(names)} exact destinations, {len(SLOTS)} indexed tasks, "
    f"{len(SCOPES)} API routes, {counts['internal']} internal links, {counts['external']} public links"
)
