#!/usr/bin/env python3
"""Bump TOD's version string everywhere it's written down.

VERSION holds the numeric base. RELEASE includes the optional -rc.N suffix. Check application manifests, the
public site, deployment tags, Helm, CI and the license together. Release notes
retain their original versions. The website's manual is generated from the docs:
run scripts/build_agent_docs.py after a bump.

    scripts/bump_version.py 9.10.0          # bump every location
    scripts/bump_version.py --check         # verify all locations agree

`--check` does not need a target version — it reads VERSION and confirms
every other location matches it, without writing anything. This is the same
check `backend/tests/unit/test_version_consistency.py` runs in CI; run it
here for a fast manual check without spinning up pytest.

"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Language manifests and local dependencies use the numeric base version.
RELEASE_PATTERN = r"(\d+\.\d+\.\d+(?:-rc\.[1-9][0-9]*)?)"


class Location:
    """One place in the repo that hard-codes the version string."""

    def __init__(
        self, path: str, pattern: str, description: str, *, separator: str = "."
    ):
        self.path = REPO_ROOT / path
        self.separator = separator
        # `pattern` must contain exactly one capture group around the version.
        self.regex = re.compile(pattern)
        self.description = description

    def current(self) -> str:
        text = self.path.read_text()
        matches = self.regex.findall(text)
        if len(matches) != 1:
            raise SystemExit(
                f"{self.path.relative_to(REPO_ROOT)}: expected exactly 1 match for "
                f"{self.description!r}, found {len(matches)} — the file format may "
                f"have changed; update the pattern in scripts/bump_version.py"
            )
        return matches[0].replace(self.separator, ".")

    def bump(self, new_version: str) -> tuple[str, str]:
        text = self.path.read_text()
        old = self.current()
        source = old.replace(".", self.separator)
        target = new_version.replace(".", self.separator)
        new_text, count = self.regex.subn(
            lambda m: m.group(0).replace(source, target), text
        )
        if count != 1:
            raise SystemExit(
                f"{self.path.relative_to(REPO_ROOT)}: expected exactly 1 substitution for "
                f"{self.description!r}, made {count}"
            )
        self.path.write_text(new_text)
        return old, new_version


class ReleaseLocation(Location):
    """Public source and application tags include the release candidate suffix."""


LOCATIONS = [
    Location("VERSION", r"\d+\.\d+\.\d+", "the version file itself"),
    ReleaseLocation("RELEASE", "^" + RELEASE_PATTERN + "$", "release identifier"),
    Location(
        "scripts/restore.sh",
        r'(?m)^SCRIPT_VERSION="(\d+\.\d+\.\d+)"$',
        "the restore script's own version",
    ),
    Location(
        "local-agent/pyproject.toml",
        r'(?m)^version = "(\d+\.\d+\.\d+)\.dev0"$',
        "local companion development version",
    ),
    Location(
        "remote-agent/Cargo.toml", r'(?m)^version = "(\d+\.\d+\.\d+)"', "agent version"
    ),
    Location(
        "remote-agent/Cargo.lock",
        r'name = "tod-agent"\nversion = "(\d+\.\d+\.\d+)"',
        "agent lock",
    ),
    Location(
        "infrastructure/dependencies/Dockerfile.prometheus",
        r"common/version\.Branch=tod-(\d+\.\d+\.\d+)'",
        "Prometheus and promtool TOD build branch",
    ),
    Location(
        "frontend/package.json",
        r'"version":\s*"(\d+\.\d+\.\d+)"',
        "npm package version",
    ),
    Location(
        "frontend/package-lock.json",
        r'\A\{\n  "name": "frontend",\n  "version": "(\d+\.\d+\.\d+)"',
        "npm lockfile top-level version",
    ),
    Location(
        "frontend/package-lock.json",
        r'"packages": \{\n    "": \{\n      "name": "frontend",\n      "version": "(\d+\.\d+\.\d+)"',
        "npm lockfile root-package version (packages[''])",
    ),
    Location(
        "backend/pyproject.toml",
        r'version\s*=\s*"(\d+\.\d+\.\d+)"',
        "hatchling project version",
    ),
    Location(
        "backend/app/config.py",
        r'APP_VERSION:\s*str\s*=\s*"(\d+\.\d+\.\d+)"',
        "Pydantic Settings APP_VERSION default",
    ),
    Location(
        "docs/CONFIGURATION.md",
        r"\| `APP_VERSION` \| `(\d+\.\d+\.\d+)` \|",
        "APP_VERSION row in the config reference table",
    ),
    ReleaseLocation(
        "docs/website/index.html",
        r'"softwareVersion":\s*"(\d+\.\d+\.\d+(?:-rc\.[1-9][0-9]*)?)"',
        "JSON-LD softwareVersion on the marketing site",
    ),
    ReleaseLocation(
        "infrastructure/helm/Chart.yaml",
        r'appVersion:\s*"(\d+\.\d+\.\d+(?:-rc\.[1-9][0-9]*)?)"',
        "Helm chart appVersion (NOT the chart's own `version:` field, which is independent)",
    ),
    Location(
        "LICENSE",
        r"Licensed Work:\s+The Other Dude v(\d+\.\d+\.\d+)",
        "BSL license header",
    ),
]

# Explorer reads both the numeric resource and its display strings.
# Keep the fourth Windows component at zero, including in the assembly manifest.
WINDOWS_SETUP = "remote-agent/installer/windows"
LOCATIONS.append(
    Location(
        f"{WINDOWS_SETUP}/setup.manifest",
        r'<assemblyIdentity [^>]*name="TheOtherDude\.AgentSetup" [^>]*version="(\d+\.\d+\.\d+)\.0"',
        "Windows installer assembly version",
    )
)
for field in ("File", "Product"):
    LOCATIONS.extend(
        [
            Location(
                f"{WINDOWS_SETUP}/setup.rc",
                rf"(?m)^{field.upper()}VERSION (\d+,\d+,\d+),0$",
                f"Windows installer numeric {field}Version",
                separator=",",
            ),
            Location(
                f"{WINDOWS_SETUP}/setup.rc",
                rf'VALUE "{field}Version", "(\d+\.\d+\.\d+)\\0"',
                f"Windows installer {field}Version string",
            ),
        ]
    )

# Check the status table independently of the JSON-LD version.
LOCATIONS.append(
    ReleaseLocation(
        "docs/website/index.html",
        r"<tr><td>Version</td><td>(\d+\.\d+\.\d+(?:-rc\.[1-9][0-9]*)?)</td></tr>",
        "Version row in the marketing site's status table",
    )
)


LOCATIONS.append(
    Location(
        "backend/uv.lock",
        r'name = "the-other-dude-backend"\nversion = "(\d+\.\d+\.\d+)"',
        "uv lockfile root project version",
    )
)


# These files repeat the release tag. Match the syntax, so vendor versions
# and independently versioned container tags stay unchanged.
class RepeatedVersion(Location):
    def current(self) -> str:
        tags = self.regex.findall(self.path.read_text())
        if not tags or len(set(tags)) != 1:
            raise SystemExit(f"Missing or inconsistent release versions in {self.path}")
        return tags[0]

    def bump(self, new_version: str) -> tuple[str, str]:
        old = self.current()
        self.path.write_text(
            self.regex.sub(
                lambda m: m[0].replace(old, new_version), self.path.read_text()
            )
        )
        return old, new_version


for file in (
    "docker-compose.yml",
    "docker-compose.observability.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/release.yml",
):
    LOCATIONS.append(
        RepeatedVersion(
            file,
            r"tod-local/[\w$-]+:(\d+\.\d+\.\d+)(?![\w.-])",
            "dependency image tags",
        )
    )


class RepeatedRelease(RepeatedVersion, ReleaseLocation):
    pass


for file in ("docker-compose.prod.yml", "docker-compose.build.yml"):
    LOCATIONS.append(
        RepeatedRelease(
            file, r"TOD_VERSION:-" + RELEASE_PATTERN + r"\}", "application images"
        )
    )

for owner, location in (
    ("tod-local", RepeatedVersion),
    ("ghcr.io/theotherdude-net/tod", RepeatedRelease),
):
    LOCATIONS.append(
        location(
            "infrastructure/helm/values.yaml",
            rf'repository: {re.escape(owner)}/[\w-]+\s+tag: "' + RELEASE_PATTERN + '"',
            "chart image tags",
        )
    )

for file in (
    "docs/USER-GUIDE.md",
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/DEPLOYMENT.md",
):
    LOCATIONS.append(
        RepeatedVersion(
            file,
            r"(?m)(?:^## |tod-local/[\w$-]+:)(\d+\.\d+\.\d+)\b",
            "base version",
        )
    )

for file in (
    "README.md",
    "QUICKSTART.md",
    "docs/README.md",
    "docs/DEPLOYMENT.md",
    "infrastructure/helm/README.md",
    "docs/website/index.html",
):
    LOCATIONS.append(
        RepeatedRelease(
            file,
            r"(?m)(?:git clone --branch v|tod/(?:blob|tree)/v|TOD_VERSION=|Updating TOD \("
            r"|Upgrading to |Use the `v|source and matching `"
            r"|application tags `|tod-|^## Release |<span>|Explore the |stated change date for version )"
            + RELEASE_PATTERN
            + r"\b",
            "current installation and website release references",
        )
    )


RELEASE_DATES = (
    Location(
        "backend/app/license.py",
        r'RELEASE_DATE = date.fromisoformat\("(\d{4}-\d{2}-\d{2})"\)',
        "API release date",
    ),
    Location(
        "frontend/src/lib/version.ts",
        r"RELEASE_DATE = '(\d{4}-\d{2}-\d{2})'",
        "web release date",
    ),
)


def check(expected: str) -> list[str]:
    """Return a list of human-readable mismatches; empty means all consistent."""
    problems = []
    release = LOCATIONS[1].current()
    if release.split("-")[0] != expected:
        problems.append(f"  RELEASE {release!r} does not match VERSION {expected!r}")
    for loc in LOCATIONS:
        found = loc.current()
        if found != (release if isinstance(loc, ReleaseLocation) else expected):
            problems.append(
                f"  {loc.path.relative_to(REPO_ROOT)}: has {found!r}, expected {expected!r} ({loc.description})"
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("new_version", nargs="?", help="new version, e.g. 9.10.0")
    group.add_argument(
        "--check", action="store_true", help="verify consistency, don't write"
    )
    parser.add_argument(
        "--release-date",
        type=date.fromisoformat,
        help="Release day (default UTC today on version change)",
    )
    args = parser.parse_args()

    if args.check:
        version_loc = LOCATIONS[0]
        expected = version_loc.current()
        problems = check(expected)
        dates = {date.fromisoformat(loc.current()) for loc in RELEASE_DATES}
        if len(dates) != 1 or (args.release_date and args.release_date not in dates):
            problems.append("  Check API and web release dates")
        if problems:
            print(f"Version mismatch — VERSION says {expected!r}:", file=sys.stderr)
            print("\n".join(problems), file=sys.stderr)
            return 1
        print(f"All {len(LOCATIONS)} locations agree: {LOCATIONS[1].current()}")
        return 0

    if not args.new_version:
        parser.error("new_version is required unless --check is given")
    if not re.fullmatch(RELEASE_PATTERN, args.new_version):
        parser.error(
            f"'{args.new_version}' doesn't look like a release (X.Y.Z or X.Y.Z-rc.N)"
        )

    if args.release_date or args.new_version != LOCATIONS[1].current():
        release = args.release_date or datetime.now(timezone.utc).date()
        for loc in RELEASE_DATES:
            loc.bump(release.isoformat())
        print(f"Release date {release}")
    print(f"Bumping to {args.new_version}:")
    for loc in LOCATIONS:
        old, new = loc.bump(
            args.new_version
            if isinstance(loc, ReleaseLocation)
            else args.new_version.split("-")[0]
        )
        rel = loc.path.relative_to(REPO_ROOT)
        if old == new:
            print(f"  {rel}: already {new} ({loc.description})")
        else:
            print(f"  {rel}: {old} -> {new} ({loc.description})")

    print("\nRun python3 scripts/build_agent_docs.py, review the diff, then commit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
