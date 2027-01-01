"""Assemble the V10 website locally. Only --refresh-books needs the print tools."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "docs/guide"
BOOKS = GUIDE / "books"
REVIEW = BOOKS / "edition.json"
INSTALL = "TOD-V10-Installation-Guide.pdf"
PRODUCT = "TOD-V10-Product-Manual.pdf"


def python(*args):
    # Checks in the reference and PDF readers must run even under PYTHONOPTIMIZE.
    subprocess.run([sys.executable, "-E", "-B", *args], cwd=GUIDE, check=True)


def render(site, *, mode, manifest=None):
    args = ["--pdf", site / INSTALL]
    dest = site / "index.html"
    if mode != "print":
        args += ["--manual-pdf", site / PRODUCT]
    if mode == "offline":
        dest = site.with_name(site.name + ".html")
        args += ["--embed"]
    else:
        args += ["--copy-assets"]
    if mode in ("web", "public"):
        args += ["--web-aliases", "--manifest", manifest]
    if mode == "public":
        args += ["--public-release"]
    python("site/render.py", "--output", dest, *args)
    return dest


def print_books(site):
    """Render both books from the same sources and check them before replacing either."""
    pdf_python = os.environ.get("PDF_PYTHON", sys.executable)
    env = {**os.environ, "V10_PRINT_QA": str(GUIDE / "site/qa"), "PDF_PYTHON": pdf_python}
    subprocess.run(["node", "print/install.cjs", site / INSTALL], cwd=GUIDE, env=env, check=True)
    preview = render(site, mode="print")
    subprocess.run(["node", "site/print.cjs", preview, site / PRODUCT], cwd=GUIDE, env=env, check=True)
    subprocess.run(
        [pdf_python, "-E", "-B", "site/tests/check-pdf.py", site / PRODUCT], cwd=GUIDE, env=env, check=True
    )


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def edition(site, files):
    # The generated reader includes the lesson, articles, route tables, times and captions.
    # Pin the linked artwork, fonts, media and books as well. Separate URL aliases can change
    # without altering the printed material.
    linked = {"images", "figures", "fonts", "media"}
    checks = {
        name: digest(site / name)
        for name in files
        if name in {"index.html", INSTALL, PRODUCT} or Path(name).parts[0] in linked
    }
    for source in (
        "print/install.cjs",
        "print/install.css",
        "print/lesson.cjs",
        "site/print.cjs",
        "site/print.css",
    ):
        checks[source] = digest(GUIDE / source)
    return checks


def verify_edition(reviewed, current):
    changed = [name for name in reviewed.keys() | current.keys() if reviewed.get(name) != current.get(name)]
    if changed:
        raise ValueError(
            "The reader and reviewed books differ. Check the changes and run "
            "python3 scripts/build_website.py --refresh-books to rebuild and verify them. "
            "Changed files include " + ", ".join(sorted(changed)[:8])
        )


def check_site(site, manifest, extra=()):
    expected = json.loads(manifest.read_text())
    if extra:
        expected = sorted([*expected, *extra])
    paths = list(site.rglob("*"))
    if (
        any(p.is_symlink() for p in paths)
        or sorted(p.relative_to(site).as_posix() for p in paths if p.is_file()) != expected
    ):
        raise ValueError("Unexpected or missing public files")
    python("site/tests/web-assets.py", site)
    return expected


def add_site_analytics(site):
    """Share one local script between the reader and checklists. Skip redirect and error pages."""
    with (site / "analytics.js").open("xb") as output:
        output.write((GUIDE / "site/analytics.js").read_bytes())
    for name, prefix in (("index.html", ""), ("agents/index.html", "../")):
        page = site / name
        html = page.read_text(encoding="utf-8")
        if html.count("</body>") != 1:
            raise ValueError(f"Expected one closing body tag in {name}")
        tag = f'<script defer src="{prefix}analytics.js"></script>\n'
        page.write_text(html.replace("</body>", tag + "</body>"), encoding="utf-8")


def assemble(work, *, refresh=False):
    site = work / "tod-v10"
    site.mkdir()
    if refresh:
        print_books(site)
    else:
        for book in (INSTALL, PRODUCT):
            shutil.copyfile(BOOKS / book, site / book)
    manifest = work / "files.json"
    render(site, mode="web", manifest=manifest)
    expected = check_site(site, manifest)
    current = edition(site, expected)
    if refresh:
        candidate = work / "edition.json"
        candidate.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
        for book in (INSTALL, PRODUCT):
            (site / book).replace(BOOKS / book)
        candidate.replace(REVIEW)
        print("Refreshed both books and their edition record. Inspect the printed pages before committing.")
    else:
        verify_edition(json.loads(REVIEW.read_text()), current)
        print(f"Checked {len(expected)} public files, including both reviewed books.")
    return site


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true", help="Build and check in a temporary folder")
    modes.add_argument("--output", type=Path, help="Write the checked public tree to a new directory")
    modes.add_argument(
        "--refresh-books", action="store_true", help="Rebuild and verify both tracked PDFs locally"
    )
    parser.add_argument(
        "--offline", action="store_true", help="Also create a standalone HTML file beside --output"
    )
    parser.add_argument(
        "--site-analytics", action="store_true", help="Include Crowbar for the official website only"
    )
    parser.add_argument(
        "--public-release", action="store_true", help="Link the published V10 archive and checksum on the website"
    )
    args = parser.parse_args()
    if args.public_release and args.refresh_books:
        parser.error("--public-release does not apply to print editions")
    if args.site_analytics and args.refresh_books:
        parser.error("--site-analytics does not apply to print editions")
    if args.offline and not args.output:
        parser.error("--offline needs --output")
    output = args.output
    if output:
        offline = output.with_name(output.name + ".html")
        for target in [output, offline] if args.offline else [output]:
            if os.path.lexists(target):
                parser.error(f"{target} already exists. Choose a new path.")
        output.parent.mkdir(parents=True, exist_ok=True)

    python(REPO / "scripts/build_agent_docs.py", "--check")
    python(REPO / "scripts/sync_visual_assets.py", "--check")
    parent = output.parent if output else BOOKS if args.refresh_books else None
    with tempfile.TemporaryDirectory(prefix=".reader-", dir=parent) as tmp:
        work = Path(tmp).resolve()
        site = assemble(work, refresh=args.refresh_books)
        # The reviewed reader stays reproducible even before a release is public.
        if args.public_release:
            render(site, mode="public", manifest=work / "files.json")
        if args.site_analytics:
            add_site_analytics(site)
        if args.public_release or args.site_analytics:
            extra = ("analytics.js",) if args.site_analytics else ()
            public = check_site(site, work / "files.json", extra=extra)
            print(f"Checked {len(public)} files for publication.")
        if args.public_release:
            python("site/downloads.py", site)
        if output:
            if args.offline:
                render(site, mode="offline").rename(offline)
            site.rename(output)
            print(f"Ready at {output / 'index.html'}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
