"""Run on stdin in the final API image as its default user, without volumes or network."""

import os
from pathlib import Path

from app.services.rks_evidence import matches


def require(ok, message):
    if not ok:
        raise SystemExit(message)


require(os.getuid() != 0, "Expected the API image's unprivileged user")
docs = Path("/usr/local/share/doc/rks")
for name in ("rust/COPYRIGHT-library.html", "rust/version.txt", "RKS-Cargo.toml"):
    require((docs / name).stat().st_size, f"Empty notice file {name}")

packages = (docs / "packages.txt").read_text().splitlines()
external = 0
for row in packages:
    package, license_id = row.split("|", 1)
    require(license_id, f"No license metadata for {package}")
    if " (/rks/crates/" in package:
        continue
    name, version = package.removesuffix(" (proc-macro)").rsplit(" v", 1)
    directory = docs / f"{name}-{version}"
    require(
        any(p.is_file() and p.stat().st_size for p in directory.iterdir()),
        f"Missing top-level notice for {package}",
    )
    if "Unicode-3.0" in license_id:
        require(
            (directory / "LICENSE-UNICODE").is_file(),
            f"Missing Unicode notice for {package}",
        )
    if name == "libsqlite3-sys":
        require((directory / "SQLite.txt").stat().st_size, "Missing SQLite attribution")
    external += 1

require(external > 0, "Empty dependency inventory")
events = [{"kind": "offline"}, {"kind": "recovered"}]
require(matches(events, "OFFLINE") == [0], "RKS search did not find the expected event")
require(matches(events, "absent") == [], "RKS returned unexpected matches")
print(f"RKS search and notice checks passed for {external} external crates")
