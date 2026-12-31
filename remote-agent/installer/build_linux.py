"""Bundle a locally built Linux poller, unit and notices without network access."""

import argparse
import gzip
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARCH = {62: ("x64", "x86_64"), 183: ("arm64", "aarch64")}


def machine(body: bytes) -> tuple[str, str]:
    if (
        len(body) < 64
        or body[:6] != b"\x7fELF\x02\x01"
        or (cpu := int.from_bytes(body[18:20], "little")) not in ARCH
    ):
        raise ValueError("Expected a Linux x64 or ARM64 binary")
    return ARCH[cpu]


def notices(target: str) -> bytes:
    """Include the license files for the locked dependency graph of this target."""
    manifest = subprocess.check_output(
        [
            "cargo",
            "metadata",
            "--format-version=1",
            "--locked",
            "--offline",
            "--filter-platform",
            target,
        ],
        cwd=HERE.parent,
    )
    result = bytearray()
    for p in sorted(
        json.loads(manifest)["packages"], key=lambda p: (p["name"], p["version"])
    ):
        if p["source"] is None:
            continue
        root = Path(p["manifest_path"]).parent
        title = f"{p['name']} {p['version']}  {p['license'] or p['license_file'] or ''}"
        result.extend(("\n\n" + title + "\n" + "-" * len(title) + "\n").encode())
        files = {
            f
            for f in root.iterdir()
            if f.is_file()
            and f.name.upper().startswith(("LICENSE", "COPYING", "NOTICE", "COPYRIGHT"))
        }
        if p["license_file"]:
            files.add(root / p["license_file"])
        for f in sorted(files):
            if not f.resolve().is_relative_to(root) or not f.is_file():
                raise ValueError(f"Review license for {p['name']}")
            result.extend(f.read_bytes() + b"\n")
    return bytes(result)


def package(binary: Path, destination: Path, licenses: bytes) -> Path:
    body = binary.read_bytes()
    label, cpu = machine(body)
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, data in [
            ("tod-agent", body),
            ("tod-agent.service", (HERE / "tod-agent.service").read_bytes()),
            ("LICENSE", (HERE.parents[1] / "LICENSE").read_bytes()),
            ("THIRD-PARTY.txt", licenses),
        ]:
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o755 if name == "tod-agent" else 0o644
            tar.addfile(entry, io.BytesIO(data))
    payload = gzip.compress(stream.getvalue(), compresslevel=6, mtime=0)
    script = (HERE / "install.sh").read_text()
    assert script.endswith("# TOD ARCHIVE\n")
    header = script.replace("@CPU@", cpu).replace(
        "@SHA256@", hashlib.sha256(payload).hexdigest()
    )
    header = header.replace("@START@", str(header.count("\n") + 1))
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"TOD-Agent-V10-linux-{label}.run"
    path.write_bytes(header.encode() + payload)
    path.chmod(0o755)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument(
        "--out", type=Path, default=HERE.parent / "target" / "installers"
    )
    parser.add_argument(
        "--target", help="Cargo target if not using the default static musl build"
    )
    args = parser.parse_args()
    _, cpu = machine(args.binary.read_bytes())
    target = args.target or f"{cpu}-unknown-linux-musl"
    if not target.startswith(f"{cpu}-unknown-linux-"):
        parser.error("Target and binary disagree")
    result = package(args.binary, args.out, notices(target))
    print(f"{hashlib.sha256(result.read_bytes()).hexdigest()}  {result.name}")
