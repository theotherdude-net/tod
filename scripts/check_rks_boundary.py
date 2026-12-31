"""Run from any directory with Python 3.11+. No network or build required."""

import ast
import hashlib
import tomllib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
docker = root / "infrastructure/docker"
image = (docker / "Dockerfile.api").read_text()
archive = docker / "rks-0259e26.tar.gz"
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
if (
    archive.name not in image
    or digest not in image
    or "/usr/local/bin/rks" not in image
    or "/usr/local/share/doc/rks" not in image
    or "rks-notices.sh" not in image
    or not (docker / "rks-notices.sh").is_file()
):
    raise SystemExit("RKS source archive or API image pin changed")

private = {
    "rks_core",
    "record_store",
    "query_service",
    "index_engine",
    "vault_watcher",
    "event_system",
}
manifest = tomllib.loads((root / "terminal/Cargo.toml").read_text())
for name, spec in manifest["dependencies"].items():
    package = spec.get("package", name) if isinstance(spec, dict) else name
    if package.replace("-", "_") in private:
        raise SystemExit("Terminal must call the scoped TOD API")

adapter = ast.parse((root / "backend/app/services/rks_evidence.py").read_text())
methods = set()
for node in ast.walk(adapter):
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "command"
    ):
        if not node.args or not isinstance(node.args[0], ast.Constant):
            raise SystemExit("Dynamic RKS method")
        methods.add(node.args[0].value)
if methods != {"table.create", "record.insert", "record.search"}:
    raise SystemExit("Review the RKS API allowlist")
print("RKS archive, terminal dependencies and evidence methods checked")
