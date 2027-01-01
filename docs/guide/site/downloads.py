"""Resolve the public site's named download links against one stable V10 release."""

import re
import sys
from pathlib import Path

from web import REPOSITORY, release_url

ROOT = Path(__file__).resolve().parents[3]


def destination(name):
    # All three links lead to the tagged release until the publication step pins the two files.
    if name not in {"archive", "checksum", "tag"}:
        raise ValueError(f"Unknown release link {name}")
    asset = f' data-package="{name}"' if name != "tag" else ""
    return f'href="{release_url(ROOT)}"{asset}'


def bind_files(site):
    version = (ROOT / "RELEASE").read_text().strip()
    if not re.fullmatch(r"10\.\d+\.\d+", version):
        raise ValueError("Public download links require a stable V10 release")
    archive = f"{REPOSITORY}/releases/download/v{version}/tod-{version}.tar.gz"
    for page in (
        site / "index.html",
        site / "docs/quickstart.html",
        site / "docs/agent-install.html",
    ):
        html = page.read_text(encoding="utf-8")
        for name, url in (("archive", archive), ("checksum", archive + ".sha256")):
            marker = destination(name)
            if marker not in html:
                raise ValueError(f"Missing {name} in {page.name}")
            html = html.replace(marker, f'href="{url}"')
        if "data-package=" in html:
            raise ValueError(f"Unresolved release link in {page.name}")
        page.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    bind_files(Path(sys.argv[1]))
