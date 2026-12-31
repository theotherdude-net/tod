"""Opt-in Caddy setup for a stock Linux service. Never execute a saved draft."""

from pathlib import Path
import re
import secrets
import stat
import subprocess

from backend.app.https_check import origin

LIVE = Path("/etc/caddy/Caddyfile")
TOOLS = (Path("/usr/bin/caddy"), Path("/usr/bin/systemctl"))
OWNER = 0
Snapshot = tuple[int, int, int]


class CaddyError(RuntimeError):
    """A message safe to display in the installer."""


def _trusted(path: Path, *, directory: bool = False) -> bool:
    meta = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return kind(meta.st_mode) and meta.st_uid == OWNER and not meta.st_mode & 0o022


def _snapshot() -> Snapshot | None:
    if not _trusted(LIVE.parent, directory=True) or not _trusted(LIVE):
        return None
    meta = LIVE.stat()
    if meta.st_nlink != 1 or meta.st_size > 65536:
        return None
    return meta.st_dev, meta.st_ino, meta.st_ctime_ns


def _stock_service(run) -> bool:
    unit = run(
        [
            "systemctl",
            "show",
            "caddy.service",
            "--no-pager",
            "--property=ActiveState,ExecStart,ExecReload",
        ],
        text=True,
        capture_output=True,
        timeout=5,
        check=True,
    ).stdout
    if "ActiveState=active" not in unit.splitlines():
        return False
    args = re.findall(r"argv\[\]=([^;]+);", unit)
    operations = {s.strip() for s in args}
    return (
        len(args) == 2
        and bool(
            operations.intersection(
                {
                    "/usr/bin/caddy run --environ --config /etc/caddy/Caddyfile",
                    "/usr/bin/caddy run --config /etc/caddy/Caddyfile",
                }
            )
        )
        and bool(
            operations.intersection(
                {
                    "/usr/bin/caddy reload --config /etc/caddy/Caddyfile --force",
                    "/usr/bin/caddy reload --config /etc/caddy/Caddyfile",
                }
            )
        )
    )


def available(run) -> Snapshot | None:
    """Only the local package's empty file or unmodified welcome page qualifies."""
    try:
        before = _snapshot()
        if not before or not all(_trusted(tool) for tool in TOOLS):
            return None
        lines = LIVE.read_text(encoding="utf-8").splitlines()
        body = " ".join(" ".join(line.partition("#")[0] for line in lines).split())
        if body not in (
            "",
            ":80 { root * /usr/share/caddy file_server }",
            ":80 { root /usr/share/caddy file_server }",
        ):
            return None
        if _stock_service(run) and before == _snapshot():
            return before
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def site(domain: str) -> bytes:
    canonical = "https://" + domain
    if origin(canonical) != canonical:
        raise CaddyError("Use a DNS name without a port or path.")
    return (
        domain
        + """ {
\thandle /api/* {
\t\treverse_proxy 127.0.0.1:8001 {
\t\t\tflush_interval -1
\t\t}
\t}
\thandle {
\t\tencode zstd gzip
\t\treverse_proxy 127.0.0.1:3000
\t}
}
"""
    ).encode("ascii")


def activate(run, domain: str, previous: Snapshot) -> Path:
    """Stage beside the original file for atomic replacement and rollback."""
    data = site(domain)
    key = secrets.token_hex(12)
    candidate = LIVE.with_name(".tod-" + key + ".tmp")
    backup = LIVE.with_name("Caddyfile.before-tod-" + key)

    def sudo(tool, *args, content=None):
        run(
            ["sudo", "--", "/usr/bin/" + tool, *map(str, args)],
            input=content,
            capture_output=True,
            timeout=60,
            check=True,
        )

    def check_original():
        if not previous or available(run) != previous:
            raise CaddyError(
                "Caddy changed. Review the draft and configure HTTPS manually."
            )

    def reload_service():
        sudo("systemctl", "reload", "caddy.service")

    try:
        check_original()
        run(
            ["caddy", "validate", "--config", "-", "--adapter", "caddyfile"],
            input=data,
            capture_output=True,
            timeout=20,
            check=True,
        )
        if any(p.is_symlink() or p.exists() for p in (candidate, backup)):
            raise CaddyError("The staging paths already exist. Check the Caddy folder.")
        try:
            sudo("install", "-m", "0644", "/dev/stdin", candidate, content=data)
            if not _trusted(candidate) or candidate.read_bytes() != data:
                raise CaddyError(
                    "The staged Caddyfile changed. Apply the draft manually."
                )
            check_original()
            sudo("cp", "-p", "--no-clobber", "--", LIVE, backup)
            if not _trusted(backup) or backup.read_bytes() != LIVE.read_bytes():
                raise CaddyError(
                    "Could not verify the Caddyfile backup. Review the draft."
                )
            check_original()
            sudo("mv", "-T", "--", candidate, LIVE)
            try:
                reload_service()
            except (
                OSError,
                subprocess.SubprocessError,
                KeyboardInterrupt,
                SystemExit,
            ) as error:
                try:
                    if not _snapshot() or LIVE.read_bytes() != data:
                        raise OSError
                    sudo("cp", "-p", "--no-clobber", "--", backup, candidate)
                    sudo("mv", "-T", "--", candidate, LIVE)
                    reload_service()
                except (OSError, subprocess.SubprocessError) as rollback:
                    raise CaddyError(
                        f"Check Caddy manually. The original backup is {backup}."
                    ) from rollback
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                raise CaddyError(
                    f"Reload failed. The original Caddyfile was restored. Backup: {backup}"
                ) from error
        finally:
            if candidate.exists() and _trusted(candidate):
                sudo("unlink", "--", candidate)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CaddyError(
            "Automatic setup did not finish. Review the Caddy draft and service."
        ) from exc
    return backup
