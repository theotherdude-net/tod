"""Check the same TOD development boundaries locally and in CI."""

import ast
from importlib.util import resolve_name
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RULES = ("docs/DEVELOPMENT.md", ".agents/skills/tod-nanolize/SKILL.md")
ENTRIES = (
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".cursor/rules/tod.mdc",
)


def imports(path, source):
    package = ".".join(path.with_suffix("").parts[1:-1])
    for node in ast.walk(ast.parse(source, filename=str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"


# Keep these contracts usable without the running application or a network.
PURE_MODULES = {
    Path("backend/app/integrations/features.py"): {
        "dataclasses", "graphlib", "types", "typing",
    },
    Path("backend/app/integrations/sdk.py"): {
        "__future__",
        "datetime",
        "typing",
        "uuid",
        "pydantic",
    },
    Path("backend/app/license.py"): {
        "__future__",
        "base64",
        "binascii",
        "json",
        "dataclasses",
        "datetime",
        "cryptography.exceptions",
        "cryptography.hazmat.primitives.asymmetric.ed25519",
    },
}


def violations(path, source):
    if path in PURE_MODULES:
        for line, name in imports(path, source):
            if not any(
                name == dep or name.startswith(dep + ".") for dep in PURE_MODULES[path]
            ):
                yield f"{path}:{line} unreviewed dependency {name}"
        return
    forbidden = (
        ("app.routers",)
        if path.parts[2] in {"services", "integrations"}
        else ("app.routers", "app.services")
    )
    for line, name in imports(path, source):
        if path == Path("backend/app/services/winbox_reconcile.py") and name in {
            "app.routers.winbox_remote.REDIS_PREFIX",
            "app.routers.winbox_remote._close_tunnel",
            "app.routers.winbox_remote._get_redis",
        }:
            continue
        if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden):
            yield f"{path}:{line} move {name} behind the service boundary"


def main():
    errors = []
    if (ROOT / "docs/DEVELOPMENT.md").exists() or (ROOT / ".agents/skills/tod-nanolize").exists():
        for path in (*RULES, *ENTRIES):
            file = ROOT / path
            if not file.is_file() or not (body := file.read_text().strip()):
                errors.append(f"Missing instructions in {path}")
            elif path in ENTRIES:
                for required in RULES + (() if path == "AGENTS.md" else ("AGENTS.md",)):
                    if required not in body:
                        errors.append(f"{path} must reference {required}")
    for area in (
        "models/**/*.py",
        "schemas/**/*.py",
        "services/**/*.py",
        "integrations/**/*.py",
        "license.py",
    ):
        for file in (ROOT / "backend/app").glob(area):
            errors.extend(violations(file.relative_to(ROOT), file.read_text()))
    if errors:
        raise SystemExit("\n".join(errors))
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_rks_boundary.py")], check=True
    )
    print("Python import boundaries checked")


if __name__ == "__main__":
    main()
