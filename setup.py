#!/usr/bin/env python3
"""TOD Production Setup Wizard.

Interactive setup script that configures .env.prod, bootstraps OpenBao,
builds Docker images, starts the stack, and verifies service health.

Usage:
    python3 setup.py                          # Interactive mode
    python3 setup.py --collector              # Add collection to a running server
    python3 setup.py --non-interactive \\
        --generate-postgres-password \\
        --domain tod.example.com \\
        --admin-email admin@example.com \\
        --no-telemetry --yes                  # Non-interactive mode
"""

import argparse
import base64
import datetime
import getpass
import http.client
import ipaddress
import json
import os
import pathlib
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import warnings

# ── Constants ────────────────────────────────────────────────────────────────

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent
ENV_PROD = PROJECT_ROOT / ".env.prod"
INIT_SQL_TEMPLATE = PROJECT_ROOT / "scripts" / "init-postgres.sql"
INIT_SQL_RELATIVE = "./docker-data/postgres-init/init.sql"
INIT_SQL_PROD = PROJECT_ROOT / INIT_SQL_RELATIVE
OPENBAO_HEALTH_TIMEOUT = 300
COMPOSE_BASE = "docker-compose.yml"
COMPOSE_PROD = "docker-compose.prod.yml"
COMPOSE_BUILD_OVERRIDE = "docker-compose.build.yml"
COMPOSE_CMD = [
    "docker",
    "compose",
    "-f",
    COMPOSE_BASE,
    "-f",
    COMPOSE_PROD,
]

REQUIRED_PORTS = {
    8001: ("API", socket.SOCK_STREAM),
    3000: ("Frontend", socket.SOCK_STREAM),
    51820: ("WireGuard (UDP)", socket.SOCK_DGRAM),
}


# ── Color helpers ────────────────────────────────────────────────────────────


def _supports_color() -> bool:
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


_COLOR = _supports_color()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def green(t: str) -> str:
    return _c("32", t)


def yellow(t: str) -> str:
    return _c("33", t)


def red(t: str) -> str:
    return _c("31", t)


def cyan(t: str) -> str:
    return _c("36", t)


def bold(t: str) -> str:
    return _c("1", t)


def dim(t: str) -> str:
    return _c("2", t)


def banner(text: str) -> None:
    width = 62
    print()
    print(cyan("=" * width))
    print(cyan(f"  {text}"))
    print(cyan("=" * width))
    print()


def section(text: str) -> None:
    print()
    print(bold(f"--- {text} ---"))
    print()


def ok(text: str) -> None:
    print(f"  {green('✓')} {text}")


def warn(text: str) -> None:
    print(f"  {yellow('!')} {text}")


def fail(text: str) -> None:
    print(f"  {red('✗')} {text}")


def info(text: str) -> None:
    print(f"  {dim('·')} {text}")


# ── Setup Telemetry ─────────────────────────────────────────────────────────

_TELEMETRY_COLLECTOR = "https://telemetry.theotherdude.net"
# Public write-only ingestion identifier. Never use it for read or admin access.
_TELEMETRY_TOKEN = "75e320cbd48e20e3234ab4e734f86e124a903a7278e643cf6d383708a8a7fe4b"


def _collect_environment() -> dict:
    """Gather allowlisted environment info. No IPs, hostnames, or secrets."""
    env = {
        "os": platform.system(),
        "os_version": platform.release(),
        "arch": platform.machine(),
        "python": platform.python_version(),
    }
    # Docker version
    try:
        r = _run_tool(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            env["docker"] = r.stdout.strip()
    except Exception:
        pass
    # Compose version
    try:
        r = _run_tool(
            ["docker", "compose", "version", "--short"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            env["compose"] = r.stdout.strip()
    except Exception:
        pass
    # RAM (rounded to nearest GB)
    try:
        if sys.platform == "darwin":
            r = _run_tool(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if r.returncode == 0:
                env["ram_gb"] = round(int(r.stdout.strip()) / (1024**3))
        else:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        env["ram_gb"] = round(int(line.split()[1]) * 1024 / (1024**3))
                        break
    except Exception:
        pass
    return env


def _get_app_version() -> tuple[str, str]:
    """Report the packaged version even outside Git or between release tags."""
    version = "unknown"
    for name in ("RELEASE", "VERSION"):
        try:
            with (PROJECT_ROOT / name).open(encoding="ascii") as f:
                label = f.read(65)
        except (OSError, UnicodeError):
            continue
        if len(label) <= 64 and re.fullmatch(
            r"\d+\.\d+\.\d+(?:-rc\.[1-9][0-9]*)?", label.strip()
        ):
            version = label.strip()
            break

    # An unpacked archive may sit inside somebody else's Git checkout.
    if not (PROJECT_ROOT / ".git").exists():
        return version, "unknown"
    try:
        result = _run_tool(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            cwd=PROJECT_ROOT,
        )
        if result.returncode == 0 and re.fullmatch(
            r"[0-9a-f]{4,64}", result.stdout.strip()
        ):
            return version, result.stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return version, "unknown"


class SetupTelemetry:
    """Lightweight fire-and-forget telemetry for setup diagnostics.

    When enabled, sends one event per setup step to the TOD telemetry collector.
    All events use a shared anonymous token — no registration, no PII.
    """

    def __init__(self) -> None:
        self.enabled = False
        self._environment: dict = {}
        self._app_version = "unknown"
        self._build_id = "unknown"

    def enable(self) -> None:
        self.enabled = True
        self._environment = _collect_environment()
        self._app_version, self._build_id = _get_app_version()

    def step(
        self,
        step_name: str,
        result: str,
        duration_ms: int | None = None,
        error_message: str | None = None,
        error_code: str | None = None,
        metrics: dict | None = None,
    ) -> None:
        """Emit a single setup step event. No-op if disabled."""
        if not self.enabled:
            return

        event: dict = {
            "event_type": "setup",
            "severity": "error" if result == "failure" else "info",
            "phase": "setup",
            "operation": step_name,
            "result": result,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "app_version": self._app_version,
            "build_id": self._build_id,
            "environment": self._environment,
        }
        if duration_ms is not None:
            event["duration_ms"] = duration_ms
        if error_message:
            event["error"] = {"code": error_code or "cancelled"}
        if metrics:
            event["metrics"] = metrics

        self._send([event])

    def _send(self, events: list[dict]) -> None:
        """POST events to the collector. Fire-and-forget."""
        conn = http.client.HTTPSConnection("telemetry.theotherdude.net", timeout=10)
        try:
            conn.request(
                "POST",
                "/api/v1/ingest",
                body=json.dumps({"events": events}).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {_TELEMETRY_TOKEN}",
                },
            )
            with conn.getresponse() as response:
                if response.status >= 400:
                    warn("Setup diagnostics delivery was declined.")
        except (OSError, http.client.HTTPException, ValueError):
            warn("Setup diagnostics could not be delivered.")
        finally:
            conn.close()


def _run_tool(argv: list[str], **kwargs):
    """Ignore relative PATH entries and restrict privileged tools to OS directories."""
    tool = argv[0]
    if tool not in {"docker", "git", "sysctl", "sudo", "caddy", "systemctl"}:
        raise ValueError("Unexpected installer command")
    paths = [entry for entry in os.get_exec_path() if os.path.isabs(entry)]
    if tool == "sudo":
        paths = ["/usr/bin", "/bin"]
    if tool in {"caddy", "systemctl"}:
        paths = ["/usr/bin"]
    executable = shutil.which(tool, path=os.pathsep.join(paths))
    if not executable or not os.path.isabs(executable):
        raise FileNotFoundError(tool)
    return subprocess.run([executable, *argv[1:]], shell=False, **kwargs)


def ask(
    prompt: str,
    default: str = "",
    required: bool = False,
    validate=None,
) -> str:
    """Read a visible setting. Use ask_password for hidden input."""
    suffix = f" [{default}]" if default else ""
    full_prompt = f"  {prompt}{suffix}: "

    while True:
        try:
            value = input(full_prompt)
        except EOFError:
            if default:
                return default
            if required:
                raise SystemExit(
                    f"EOF reached and no default for required field: {prompt}"
                )
            return ""

        value = value.strip()
        if not value and default:
            value = default

        if required and not value:
            warn("This field is required.")
            continue

        if validate:
            error = validate(value)
            if error:
                warn(error)
                continue

        return value


def ask_password(prompt: str, *, required: bool = False, minimum: int = 12) -> str:
    """Keep hidden inputs out of visible defaults, validators and messages."""
    while True:
        try:
            with warnings.catch_warnings():
                # getpass otherwise falls back to reading with echo enabled.
                warnings.simplefilter("error", getpass.GetPassWarning)
                value = getpass.getpass(f"  {prompt}: ").strip()
        except getpass.GetPassWarning:
            raise SystemExit("Use a terminal that can hide password input.") from None
        except EOFError:
            if required:
                raise SystemExit(f"EOF reached for required field: {prompt}") from None
            return ""
        if not value and required:
            warn("This field is required.")
        elif value and len(value) < minimum:
            warn(f"Password must be at least {minimum} characters.")
            required = True
        else:
            return value


def ask_yes_no(prompt: str, default: bool = False) -> bool:
    """Ask a yes/no question."""
    hint = "Y/n" if default else "y/N"
    while True:
        try:
            answer = input(f"  {prompt} [{hint}]: ").strip().lower()
        except EOFError:
            return default
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        warn("Please enter y or n.")


def mask_secret(value: str) -> str:
    """Report only presence, including for unattended logs."""
    return "(set)" if value else "(empty)"


# ── Validators ───────────────────────────────────────────────────────────────


def validate_email(value: str) -> str | None:
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value):
        return "Please enter a valid email address."
    return None


def validate_domain(value: str) -> str | None:
    # Strip protocol if provided
    cleaned = re.sub(r"^https?://", "", value).rstrip("/")
    labels = cleaned.split(".")
    if (
        len(cleaned) > 253
        or len(labels) < 2
        or not re.fullmatch(r"[A-Za-z]{2,63}", labels[-1])
        or any(
            not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part)
            for part in labels
        )
    ):
        return "Please enter a valid domain (e.g. tod.example.com)."
    return None


# ── System checks ────────────────────────────────────────────────────────────


def check_python_version() -> bool:
    if sys.version_info < (3, 10):
        fail(f"Python 3.10+ required, found {sys.version}")
        return False
    ok(f"Python {sys.version_info.major}.{sys.version_info.minor}")
    return True


def check_docker() -> bool:
    try:
        result = _run_tool(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            fail("Docker is not running. Start Docker and try again.")
            return False
        ok("Docker Engine")
    except FileNotFoundError:
        fail("Docker is not installed.")
        return False
    except subprocess.TimeoutExpired:
        fail("Docker is not responding.")
        return False

    try:
        result = _run_tool(
            ["docker", "compose", "version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        fail("Could not check Docker Compose. Install version 2.17 or later.")
        return False

    # The base Compose file uses depends_on.restart.
    version = re.search(r"\b[vV]?(\d+)\.(\d+)", result.stdout or "")
    if result.returncode or not version or tuple(map(int, version.groups())) < (2, 17):
        fail(
            "Docker Compose 2.17 or later is required. Check 'docker compose version'."
        )
        return False
    ok(f"Docker Compose v{version[1]}.{version[2]}")
    return True


def check_ram() -> None:
    try:
        if sys.platform == "darwin":
            result = _run_tool(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode != 0:
                return
            ram_bytes = int(result.stdout.strip())
        else:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        ram_bytes = int(line.split()[1]) * 1024
                        break
                else:
                    return

        ram_gb = ram_bytes / (1024**3)
        if ram_gb < 4:
            warn(f"Only {ram_gb:.1f} GB RAM detected. 4 GB+ recommended for builds.")
        else:
            ok(f"{ram_gb:.1f} GB RAM")
    except Exception:
        info("Could not detect RAM — skipping check")


def check_ports() -> None:
    import errno

    for port, (service, kind) in REQUIRED_PORTS.items():
        try:
            # A UDP connect doesn't verify availability. Probe Docker's IPv4
            # wildcard bind and release immediately, without sending packets.
            with socket.socket(socket.AF_INET, kind) as probe:
                probe.bind(("0.0.0.0", port))
            ok(f"Port {port} ({service}) is free")
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                warn(f"Port {port} ({service}) is already in use")
            else:
                info(f"Could not check port {port} ({service}): {exc}")


def _write_private(
    path: pathlib.Path, content: bytes, *, create_only: bool = False
) -> None:
    """Publish a complete owner-only file without following destination symlinks."""
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp_path = pathlib.Path(tmp.name)
    try:
        with tmp:
            os.fchmod(tmp.fileno(), 0o600)
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        if create_only:
            os.link(temp_path, path)
        else:
            temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def backup_environment() -> None:
    ts = datetime.datetime.now().strftime("%Y%m%dT%H%M%S%f")
    backup = ENV_PROD.with_name(f".env.prod.backup.{ts}")
    _write_private(backup, ENV_PROD.read_bytes(), create_only=True)
    ok(f"Backed up existing .env.prod to {backup.name}")


def collector_file_present() -> bool:
    path = PROJECT_ROOT / COLLECTOR_ENV
    return path.exists() or path.is_symlink()


def check_existing_env(args: argparse.Namespace) -> str:
    """Offer read-only operations before explicitly replacing configuration."""
    if ENV_PROD.is_symlink():
        fail("Use a regular .env.prod file in the installation directory.")
        return "abort"
    if not ENV_PROD.exists():
        return "new"
    if not ENV_PROD.is_file():
        fail("Check the .env.prod file.")
        return "abort"
    if args.non_interactive:
        backup_environment()
        return "overwrite"

    section("Existing installation")
    print("    1) Check services")
    print("    2) Test HTTPS")
    print("    3) Exit without changes")
    print("    4) Set up the collector only (keep existing settings)")
    managed = collector_file_present()
    if not managed:
        print("    5) Back up and replace settings for a fresh installation")
    while True:
        choice = ask("Choice", default="3")
        if choice in ("1", "2", "3", "4"):
            return {"1": "services", "2": "https", "3": "abort", "4": "collector"}[
                choice
            ]
        if choice == "5":
            if managed:
                fail("Keep the existing collector settings. See the upgrade guide.")
                return "abort"
            warn(
                "Replacement generates new service passwords. For existing data, use the upgrade guide."
            )
            if ask_yes_no("Start over with empty storage?"):
                return "replace"
            return "abort"
        warn("Choose one of the numbers above.")


def preflight(args: argparse.Namespace) -> bool:
    """Leave an existing configuration alone for all maintenance actions."""
    banner("TOD V10 setup")
    if not check_python_version():
        return False
    if args.non_interactive and not check_docker():
        return False
    action = check_existing_env(args)
    if action == "abort":
        info("Setup cancelled.")
        return False
    if action == "collector":
        args.collector = True
        return True
    if action == "https":
        args.maintenance = action
        return True
    if not args.non_interactive and not check_docker():
        return False
    if action == "services":
        args.maintenance = action
        return True
    args.backup = action == "replace"
    check_ram()
    check_ports()
    return True


def test_configured_https(url: str, version: str | None) -> bool:
    """Manual check only. Load the stdlib helper without importing the server."""
    import asyncio
    from backend.app import https_check

    result = asyncio.run(https_check.test_url(url, version))
    if result["status"] == "ready":
        ok(f"HTTPS is ready. Certificate expires {result['expires'][:10]} (UTC).")
        return True
    reasons = {
        "certificate": "Check the certificate name, dates and chain of trust.",
        "unexpected": "Check the reverse proxy route to /api/health and the TOD version.",
        "timeout": "The HTTPS test timed out. Check DNS and routing from this server.",
        "unreachable": "Check DNS and access to port 443 from this server.",
        "busy": "An HTTPS test is in progress.",
    }
    warn(
        reasons.get(
            result["status"],
            "Check APP_BASE_URL in .env.prod. Use an HTTPS domain on port 443.",
        )
    )
    return False


def saved_https() -> bool:
    """Read only unambiguous installation settings. Never source the environment file."""
    from backend.app import https_check

    try:
        meta = ENV_PROD.stat()
        if (
            ENV_PROD.is_symlink()
            or not ENV_PROD.is_file()
            or meta.st_mode & 0o077
            or meta.st_nlink != 1
            or meta.st_size > 524288
            or meta.st_uid != os.getuid()
        ):
            raise ValueError
        values: dict[str, str] = {}
        for line in ENV_PROD.read_text().splitlines():
            name, eq, value = (
                line.strip().removeprefix("export ").strip().partition("=")
            )
            name = name.strip()
            if name not in ("APP_BASE_URL", "TOD_VERSION"):
                continue
            if not eq or name in values:
                raise ValueError
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            values[name] = value
        url = https_check.origin(values.get("APP_BASE_URL", ""))
        if not url:
            raise ValueError
    except (OSError, ValueError):
        fail("Check .env.prod permissions (600) and the HTTPS domain in APP_BASE_URL.")
        return False
    info(f"Checking {url} from this server.")
    return test_configured_https(url, values.get("TOD_VERSION") or None)


def check_services() -> bool:
    try:
        address = _saved_collector_ip() if collector_file_present() else None
    except (OSError, ValueError, CollectorError):
        fail("Check the collector settings and permissions before retrying.")
        return False
    return health_check({"maintenance": True, "collector_ip": address})


# ── Secret generation ────────────────────────────────────────────────────────


def generate_jwt_secret() -> str:
    return secrets.token_urlsafe(64)


def generate_encryption_key() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode()


def generate_db_password() -> str:
    return secrets.token_urlsafe(24)


def _url_quote(secret: str) -> str:
    """Percent-encode a secret for safe use in a connection URL's userinfo.

    safe="" so that @ : / ? # & and friends are all encoded. quote() is used
    rather than quote_plus() because a literal + in userinfo is a plus, not a
    space — spaces must be %20.
    """
    return urllib.parse.quote(secret, safe="")


def generate_admin_password() -> str:
    return secrets.token_urlsafe(18)


# ── Wizard sections ─────────────────────────────────────────────────────────


# Compose memory limit and a starting point for a new installation.
DATABASE_CHOICES = (
    ("compact", "512M", "Small fleets (default)"),
    ("standard", "1G", "Frequent polling"),
    ("large", "2G", "Heavier queries or more interfaces"),
)
DATABASE_PROFILES = {name: limit for name, limit, _ in DATABASE_CHOICES}


def profile_choices() -> None:
    info("PostgreSQL container memory limit")
    for name, limit, workload in DATABASE_CHOICES:
        size = f"{limit[:-1]} {limit[-1]}iB"
        print(f"    {name:<10}  {size:>7}   {workload}")


def database_memory(args: argparse.Namespace, *, edit: bool = False) -> str:
    if not edit and args.database_profile:
        return DATABASE_PROFILES[args.database_profile]

    if not edit and ENV_PROD.exists():
        for line in reversed(ENV_PROD.read_text().splitlines()):
            name, _, value = line.partition("=")
            if name.strip() == "POSTGRES_MEMORY_LIMIT":
                limit = value.split("#", 1)[0].strip().strip("\"'")
                if not re.fullmatch(r"[1-9][0-9]*[mMgG]", limit):
                    raise SystemExit(
                        "Check POSTGRES_MEMORY_LIMIT or pass --database-profile."
                    )
                info(
                    f"Keeping PostgreSQL memory limit {limit}. Use --database-profile to change it."
                )
                return limit

    if args.non_interactive:
        return DATABASE_PROFILES["compact"]

    profile_choices()
    info("For 1,000 routers polled every 20 seconds, start with standard.")
    info("Leave RAM for other services. Type a name or press Enter for compact.")
    profile = ask(
        "Database profile",
        default="compact",
        validate=lambda value: (
            None
            if value.lower() in DATABASE_PROFILES
            else "Choose compact, standard or large."
        ),
    )
    return DATABASE_PROFILES[profile.lower()]


def wizard_database(config: dict, args: argparse.Namespace) -> None:
    if not args.non_interactive:
        section("Database")
        info("Choose a PostgreSQL password with at least 12 characters.")
        info("TOD generates separate passwords for its services.")

    if args.non_interactive:
        if getattr(args, "generate_postgres_password", False):
            if ENV_PROD.exists():
                fail(
                    "Refusing to generate a new password for an existing installation."
                )
                raise SystemExit(1)
            config["postgres_password"] = generate_db_password()
        elif args.postgres_password:
            config["postgres_password"] = args.postgres_password
        else:
            fail("Choose --generate-postgres-password or supply --postgres-password.")
            raise SystemExit(1)
    else:
        config["postgres_password"] = ask_password(
            "PostgreSQL superuser password", required=True
        )

    config["app_user_password"] = generate_db_password()
    config["poller_user_password"] = generate_db_password()
    config["service_user_password"] = generate_db_password()
    config["postgres_db"] = "tod"
    config["postgres_memory_limit"] = database_memory(args)

    if not config.get("recommended"):
        ok("Database passwords configured")


def wizard_security(config: dict) -> None:
    config["jwt_secret"] = generate_jwt_secret()
    config["winbox_worker_token"] = secrets.token_urlsafe(32)
    config["encryption_key"] = generate_encryption_key()
    ok("Server keys generated. Keep a protected backup of .env.prod after setup.")


def wizard_admin(config: dict, args: argparse.Namespace) -> None:
    section("Admin Account")
    if args.non_interactive:
        config["admin_email"] = args.admin_email or "admin@the-other-dude.dev"
        if error := validate_email(config["admin_email"]):
            fail(error)
            raise SystemExit(1)
        password = args.admin_password
    else:
        automatic = config.get("recommended", False)
        config["admin_email"] = ask(
            "Admin email",
            default="" if automatic else "admin@the-other-dude.dev",
            required=True,
            validate=validate_email,
        )
        password = ""
        if not automatic:
            info("Enter a password or press Enter to auto-generate one.")
            password = ask_password("Admin password")
    config["admin_password_generated"] = not password
    config["admin_password"] = password or generate_admin_password()
    if not password:
        ok("Generated. Find FIRST_ADMIN_PASSWORD in .env.prod after installation.")


def wizard_email(config: dict, args: argparse.Namespace) -> None:
    section("Email (SMTP)")
    info("Email is used for password reset links.")
    print()

    if args.non_interactive:
        if not args.smtp_host:
            config["smtp_configured"] = False
            info("Skipped — no --smtp-host provided.")
            return
        config["smtp_configured"] = True
        config["smtp_host"] = args.smtp_host
        config["smtp_port"] = args.smtp_port or "587"
        config["smtp_user"] = args.smtp_user or ""
        config["smtp_password"] = args.smtp_password or ""
        config["smtp_from"] = args.smtp_from or ""
        if not config["smtp_from"]:
            fail("--smtp-from is required when --smtp-host is provided.")
            raise SystemExit(1)
        # Determine TLS setting: --no-smtp-tls wins if set, otherwise default True
        if args.no_smtp_tls:
            config["smtp_tls"] = False
        else:
            config["smtp_tls"] = True
        return

    if not ask_yes_no("Configure SMTP now?", default=False):
        config["smtp_configured"] = False
        info("Add email later in Settings → This installation → System email.")
        return

    config["smtp_configured"] = True
    config["smtp_host"] = ask("SMTP host", required=True)
    config["smtp_port"] = ask("SMTP port", default="587")
    config["smtp_user"] = ask("SMTP username (optional)")
    config["smtp_password"] = (
        ask_password("SMTP password (optional)", minimum=0)
        if config["smtp_user"]
        else ""
    )
    config["smtp_from"] = ask("From address", required=True, validate=validate_email)
    config["smtp_tls"] = ask_yes_no("Use TLS?", default=True)


def terminal_bind_error(value: str) -> str | None:
    try:
        address = ipaddress.IPv4Address(value)
        if address.is_loopback or any(
            address in ipaddress.IPv4Network(net)
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ):
            return None
    except ValueError:
        pass
    return "Use the Docker host's private LAN IPv4 address or 127.0.0.1."


def terminal_port_error(value: str) -> str | None:
    if (
        value.isascii()
        and value.isdecimal()
        and 1024 <= int(value) <= 65535
        and int(value) not in REQUIRED_PORTS
    ):
        return None
    return "Choose an unused TCP port from 1024 to 65535."


def wizard_terminal(config: dict, args: argparse.Namespace) -> None:
    bind, port = args.ssh_bind, args.ssh_port
    if not args.non_interactive:
        section("Operator terminal")
        info("TOD's optional SSH text dashboard shows devices, alerts and traffic.")
        info("127.0.0.1 accepts connections only from the TOD server.")
        info("For direct LAN access, use the server's private LAN IPv4 address.")
        info("This setting leaves browser access and this SSH session unchanged.")
        bind = ask(
            "SSH terminal IPv4 address", default=bind, validate=terminal_bind_error
        )
        port = ask("SSH terminal port", default=port, validate=terminal_port_error)
    if error := terminal_bind_error(bind) or terminal_port_error(port):
        raise SystemExit(error)
    config.update(ssh_bind=bind, ssh_port=int(port))


def wizard_domain(config: dict, args: argparse.Namespace) -> None:
    section("Web / Domain")
    info("Use the DNS name people will open in their browser.")
    print()

    if args.non_interactive:
        if not args.domain:
            fail("--domain is required in non-interactive mode.")
            raise SystemExit(1)
        raw = args.domain
        if error := validate_domain(raw):
            # Preserve unattended LAN installs using a literal address or local port.
            host, sep, port = re.sub(r"^https?://", "", raw).rstrip("/").partition(":")
            try:
                ipaddress.IPv4Address(host)
                local = True
            except ValueError:
                local = host == "localhost" or validate_domain(host) is None
            valid_port = not sep or (
                re.fullmatch(r"[0-9]{1,5}", port) and 0 < int(port) <= 65535
            )
            if not (args.no_https and local and valid_port):
                fail(error)
                raise SystemExit(1)
    else:
        raw = ask(
            "Production domain (e.g. tod.example.com)",
            required=True,
            validate=validate_domain,
        )

    domain = re.sub(r"^https?://", "", raw).rstrip("/")
    config["domain"] = domain

    if not args.non_interactive:
        info("HTTPS encrypts the connection between your browser and the web server.")
        info("You don’t need a certificate for your domain yet.")
        info("Caddy can request one when you activate the site.")
    if config.get("recommended"):
        use_https = True
    elif args.non_interactive:
        use_https = not getattr(args, "no_https", False)
    else:
        info("Choose No only for an isolated lab using plain HTTP.")
        use_https = ask_yes_no("Use HTTPS?", default=True)

    protocol = "https" if use_https else "http"
    config["app_base_url"] = f"{protocol}://{domain}"
    config["cors_origins"] = f"{protocol}://{domain}"

    ok(f"APP_BASE_URL={protocol}://{domain}")
    ok(f"CORS_ORIGINS={protocol}://{domain}")
    if not use_https:
        warn("HTTP is unencrypted. Sign-in cookies can travel over plain HTTP.")


# ── Reverse proxy ───────────────────────────────────────────────────────────

PROXY_EXAMPLES = PROJECT_ROOT / "infrastructure" / "reverse-proxy-examples"

PROXY_CONFIGS = {
    "caddy": {
        "label": "Caddy",
        "binary": "caddy",
        "example": PROXY_EXAMPLES / "caddy" / "Caddyfile.example",
    },
    "nginx": {
        "label": "nginx",
        "binary": "nginx",
        "example": PROXY_EXAMPLES / "nginx" / "tod.conf.example",
    },
    "apache": {
        "label": "Apache",
        "binary": "apache2",
        "alt_binary": "httpd",
        "example": PROXY_EXAMPLES / "apache" / "tod.conf.example",
    },
    "haproxy": {
        "label": "HAProxy",
        "binary": "haproxy",
        "example": PROXY_EXAMPLES / "haproxy" / "haproxy.cfg.example",
    },
    "traefik": {
        "label": "Traefik",
        "binary": "traefik",
        "example": PROXY_EXAMPLES / "traefik" / "traefik-dynamic.yaml.example",
    },
}


def _detect_proxy(name: str, cfg: dict) -> bool:
    """Check if a reverse proxy binary is installed."""
    binary = cfg["binary"]
    if shutil.which(binary):
        return True
    alt = cfg.get("alt_binary")
    if alt and shutil.which(alt):
        return True
    return False


def wizard_reverse_proxy(config: dict, args: argparse.Namespace) -> None:
    section("Web server")
    for key in ("proxy_choice", "proxy_type", "proxy_path", "caddy_setup"):
        config.pop(key, None)
    config["proxy_configured"] = False
    if config["app_base_url"].startswith("http://"):
        if args.non_interactive and args.proxy not in (None, "skip"):
            fail(
                "An HTTPS proxy requires HTTPS. Remove --no-https or choose --proxy skip."
            )
            raise SystemExit(1)
        info("HTTP selected. Skipping HTTPS proxy generation.")
        return
    info("Choose your web server for a draft, or skip if you already handle HTTPS.")
    print()

    if args.non_interactive:
        proxy_val = args.proxy or "skip"
        if proxy_val == "skip":
            config["proxy_configured"] = False
            info(
                "Skipped. Example configs are in infrastructure/reverse-proxy-examples/"
            )
            return
        valid_proxies = list(PROXY_CONFIGS.keys())
        if proxy_val not in valid_proxies:
            fail(f"--proxy must be one of: {', '.join(valid_proxies)}, skip")
            raise SystemExit(1)
        selected = proxy_val
    else:
        if not ask_yes_no("Generate a reverse proxy draft?", default=True):
            config["proxy_configured"] = False
            info(
                "Skipped. Example configs are in infrastructure/reverse-proxy-examples/"
            )
            return

        # Detect installed proxies
        detected = []
        for name, cfg in PROXY_CONFIGS.items():
            if _detect_proxy(name, cfg):
                detected.append(name)

        if detected:
            print()
            info(f"Detected: {', '.join(PROXY_CONFIGS[n]['label'] for n in detected)}")
        else:
            print()
            info("No reverse proxy detected on this system.")

        # Show menu
        print()
        print("  Choose your web server software.")
        choices = list(PROXY_CONFIGS.keys())
        for i, name in enumerate(choices, 1):
            label = PROXY_CONFIGS[name]["label"]
            tag = f" {green('(detected)')}" if name in detected else ""
            print(f"    {bold(f'{i})')} {label}{tag}")
        print(f"    {bold(f'{len(choices) + 1})')} Skip — I'll configure it myself")
        print()

        while True:
            choice = input(f"  Choice [1-{len(choices) + 1}]: ").strip()
            if not choice.isdigit():
                warn("Please enter a number.")
                continue
            idx = int(choice) - 1
            if idx == len(choices):
                config["proxy_configured"] = False
                info(
                    "Skipped. Example configs are in infrastructure/reverse-proxy-examples/"
                )
                return
            if 0 <= idx < len(choices):
                break
            warn(f"Please enter 1-{len(choices) + 1}.")

        selected = choices[idx]
    if config.get("review_proxy"):
        config["proxy_choice"] = selected
        if (
            selected == "caddy"
            and not args.non_interactive
            and config.get("interactive")
            and not ENV_PROD.exists()
            and "caddy" in detected
        ):
            offer_caddy(config)
        return
    save_proxy_draft(config, selected)


def offer_caddy(config: dict) -> None:
    from scripts import setup_caddy

    previous = setup_caddy.available(_run_tool)
    if not previous:
        info("Keep your current Caddy settings. Review and apply the draft manually.")
        return
    domain = config["domain"].lower()
    section("Optional Caddy setup")
    info(f"Serve https://{domain} with Caddy’s automatic certificate management.")
    info("Use a public DNS name pointing here, with ports 80 and 443 reachable.")
    info("Caddy can request a public certificate. For private sites, keep the draft.")
    info("Send /api/* to 127.0.0.1:8001 and other requests to 127.0.0.1:3000.")
    info(
        "After TOD starts, use sudo to back up /etc/caddy/Caddyfile, replace the welcome page and reload Caddy."
    )
    if ask_yes_no("Activate Caddy after installation?"):
        config["caddy_setup"] = previous


def save_proxy_draft(config: dict, selected: str) -> None:
    cfg = PROXY_CONFIGS[selected]
    domain = config["domain"]
    # Render outside watched directories. Installing a partial file can trigger
    # a reload, and a standalone HAProxy example must never replace a live config.
    if config.get("caddy_setup") and selected == "caddy":
        from scripts import setup_caddy

        output = setup_caddy.site(domain.lower()).decode("ascii")
    else:
        template = cfg["example"].read_text()
        output = template.replace("tod.example.com", domain).replace(
            "YOUR_TOD_HOST", "127.0.0.1"
        )
    suffix = cfg["example"].with_suffix("").suffix or ".caddy"
    directory = PROJECT_ROOT / "proxy-drafts"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink():
        raise ValueError("Refusing a symlinked proxy draft directory")
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=directory,
        delete=False,
        prefix=f"tod-{selected}-",
        suffix=suffix,
    ) as draft:
        draft.write(output)
    config.update(proxy_configured=True, proxy_type=cfg["label"], proxy_path=draft.name)
    ok(f"Saved {cfg['label']} draft: {draft.name}")
    if config.get("caddy_setup"):
        info("Caddy activation will wait for healthy services.")
        return
    info(
        "Defaults assume a host-native proxy on the TOD machine. Check upstream addresses and TLS."
    )
    info(
        "Review the draft, back up the live configuration, validate and reload separately."
    )
    info("See the V10 manual under HTTPS.")


def wizard_telemetry(
    config: dict, telem: SetupTelemetry, args: argparse.Namespace
) -> None:
    section("Anonymous Diagnostics")
    if args.no_telemetry:
        config["telemetry_enabled"] = False
        info("No diagnostics will be sent.")
        return

    if args.non_interactive:
        enabled = args.telemetry
    else:
        info("Optional setup reports go to telemetry.theotherdude.net.")
        info("They include step results, timing, error types, TOD version and build,")
        info("OS, architecture, Python, Docker, Compose and rounded memory size.")
        info("They exclude router data, passwords and configuration values.")
        enabled = ask_yes_no("Send anonymous diagnostics?", default=False)

    config["telemetry_enabled"] = enabled
    if enabled:
        telem.enable()
        ok("Setup diagnostics enabled.")
    else:
        info("No diagnostics will be sent.")


def _read_version() -> str:
    """Read the version string from the VERSION file."""
    version_file = PROJECT_ROOT / "VERSION"
    if version_file.exists():
        return version_file.read_text().strip()
    return "latest"


def wizard_build_mode(config: dict, args: argparse.Namespace) -> None:
    """Ask whether to use pre-built images or build from source."""
    section("Build Mode")

    if COMPOSE_CMD[-2:] == ["-f", COMPOSE_BUILD_OVERRIDE]:
        del COMPOSE_CMD[-2:]
    version = (PROJECT_ROOT / "RELEASE").read_text().strip()
    candidate = "-rc." in version
    config["tod_version"] = version

    if args.non_interactive:
        mode = getattr(args, "build_mode", None) or (
            "source" if candidate else "prebuilt"
        )
        config["build_mode"] = mode
        if mode == "source":
            COMPOSE_CMD.extend(["-f", COMPOSE_BUILD_OVERRIDE])
            ok("Build TOD V10 from source")
        else:
            ok("Use pre-built TOD V10 images from GHCR")
        return

    print("  Choose how to install TOD V10.")
    print()
    if candidate:
        info("Press Enter to build this copy locally.")
    print(f"    {bold('1.')} {green('Pre-built images')}")
    print("       Pull ready-to-run images from GitHub Container Registry.")
    print("       Fast install, no compilation needed.")
    print()
    print(f"    {bold('2.')} Build from source")
    print("       Compile Go, Python, and Node.js locally.")
    print("       Requires 4+ GB RAM and takes 5-15 minutes.")
    print()

    while True:
        default = "2" if candidate else "1"
        choice = input(f"  Choice [1/2, default {default}]: ").strip() or default
        if choice == "1":
            config["build_mode"] = "prebuilt"
            ok("Pre-built images from GHCR")
            break
        elif choice == "2":
            config["build_mode"] = "source"
            COMPOSE_CMD.extend(["-f", COMPOSE_BUILD_OVERRIDE])
            ok("Build from source")
            break
        else:
            warn("Please enter 1 or 2.")


# ── Summary ──────────────────────────────────────────────────────────────────


def wizard_settings(
    config: dict, telem: SetupTelemetry, args: argparse.Namespace
) -> None:
    recommended = False
    if not args.non_interactive and not ENV_PROD.exists():
        section("Install TOD V10")
        print("    1) Recommended · generated passwords and encrypted browser access")
        print(
            "    2) Customize · choose the build, passwords, email, terminal and diagnostics"
        )
        info(
            "By default, you can open the SSH text dashboard only from the TOD server."
        )
        info(
            "Recommended uses the compact database. You can edit it before installing."
        )
        profile_choices()
        recommended = (
            ask(
                "Setup",
                default="1",
                validate=lambda value: (
                    None if value in ("1", "2") else "Choose 1 or 2."
                ),
            )
            == "1"
        )

    config.update(recommended=recommended, review_proxy=True)
    defaults = args
    if recommended:
        config.update(telemetry_enabled=False, smtp_configured=False)
        defaults = argparse.Namespace(
            **{
                **vars(args),
                "non_interactive": True,
                "generate_postgres_password": True,
            }
        )
    else:
        wizard_telemetry(config, telem, args)
    wizard_build_mode(config, defaults)
    wizard_database(config, defaults)
    wizard_security(config)
    wizard_admin(config, args)
    if recommended:
        info("Add email later in Settings → This installation → System email.")
    else:
        wizard_email(config, args)
    wizard_domain(config, args)
    wizard_terminal(config, defaults)
    wizard_reverse_proxy(config, args)
    wizard_collector(config, args)


def edit_choice(config: dict, args: argparse.Namespace) -> None:
    print("    1) Database profile   2) Admin email     3) Site and web server")
    print("    4) Collector          5) System email    6) Operator terminal")
    print("    7) Build mode         8) Back to review")
    choice = ask(
        "Edit",
        default="8",
        validate=lambda value: None if value in tuple("12345678") else "Choose 1–8.",
    )
    if choice == "1":
        config["postgres_memory_limit"] = database_memory(args, edit=True)
    elif choice == "2":
        config["admin_email"] = ask(
            "Admin email",
            default=config["admin_email"],
            required=True,
            validate=validate_email,
        )
    elif choice == "3":
        wizard_domain(config, args)
        wizard_reverse_proxy(config, args)
    elif choice == "4":
        config.pop("collector_ip", None)
        wizard_collector(
            config, argparse.Namespace(**{**vars(args), "collector_ip": None})
        )
    elif choice == "5":
        wizard_email(config, args)
    elif choice == "6":
        wizard_terminal(config, args)
    elif choice == "7":
        wizard_build_mode(config, args)


def review_settings(config: dict) -> None:
    banner("Review installation")
    limit = config["postgres_memory_limit"]
    profile = next(
        (name for name, value in DATABASE_PROFILES.items() if limit == value), "custom"
    )
    selected = config.get("proxy_choice")
    if config.get("caddy_setup"):
        proxy = "Caddy · back up the welcome page, activate and reload"
    elif selected:
        proxy = PROXY_CONFIGS[selected]["label"] + " · save draft in proxy-drafts/"
    elif config["app_base_url"].startswith("https://"):
        proxy = "Managed separately"
    else:
        proxy = "HTTP only"
    rows = [
        ("Site", config["app_base_url"]),
        ("Web server", proxy),
        ("Administrator", config["admin_email"]),
        (
            "Admin password",
            "Generated · FIRST_ADMIN_PASSWORD in .env.prod"
            if config.get("admin_password_generated")
            else "Set privately",
        ),
        ("Database", f"{profile} · {limit} memory limit"),
        (
            "System email",
            config["smtp_host"]
            if config.get("smtp_configured")
            else "Set up later in Settings",
        ),
        (
            "Operator terminal",
            f"{config.get('ssh_bind', '127.0.0.1')}:{config.get('ssh_port', 2222)}",
        ),
        ("Diagnostics", "On" if config.get("telemetry_enabled") else "Off"),
        (
            "Build",
            "Local source"
            if config.get("build_mode") == "source"
            else "Pre-built images",
        ),
    ]
    for label, value in rows:
        print(f"    {label:<20} {value}")
    if config.get("collector_ip"):
        collector_summary(config["collector_ip"])
    else:
        print(
            "    Collector            Off · add later with python3 setup.py --collector"
        )
    print()


def show_summary(config: dict, args: argparse.Namespace) -> bool:
    while True:
        review_settings(config)
        if args.yes:
            ok("Auto-confirmed (--yes)")
            return True
        if args.non_interactive:
            return ask_yes_no("Write .env.prod with these settings?", default=True)
        print("    Enter  Install     E  Edit     Q  Cancel")
        try:
            answer = input("  Choice: ").strip().lower()
        except EOFError:
            return False
        if answer in ("", "y", "yes"):
            return True
        if answer in ("q", "n", "no"):
            return False
        if answer == "e":
            edit_choice(config, args)
        else:
            warn("Press Enter to install, E to edit or Q to cancel.")


# ── File writers ─────────────────────────────────────────────────────────────


def write_env_prod(config: dict) -> None:
    """Write the .env.prod file."""
    # Re-running setup must not discard the keys for persistent OpenBao storage.
    bao_credentials = {
        "OPENBAO_TOKEN": "PLACEHOLDER_RUN_SETUP",
        "BAO_UNSEAL_KEY": "PLACEHOLDER_RUN_SETUP",
    }
    if ENV_PROD.exists():
        for line in ENV_PROD.read_text().splitlines():
            name, sep, value = line.partition("=")
            name = name.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if sep and name == "CREDENTIAL_ENCRYPTION_KEY":
                if not value:
                    raise ValueError("Existing credential encryption key is empty")
                config["encryption_key"] = value
            if (
                sep
                and name in bao_credentials
                and value
                and value != "PLACEHOLDER_RUN_SETUP"
            ):
                bao_credentials[name] = value

    db = config["postgres_db"]
    pg_pw = config["postgres_password"]
    app_pw = config["app_user_password"]
    poll_pw = config["poller_user_password"]
    ts = datetime.datetime.now().isoformat(timespec="seconds")

    # Passwords embedded in a connection URL must be percent-encoded, or a
    # special character (notably @) is parsed as the userinfo/host separator
    # and the connection fails. POSTGRES_PASSWORD below stays raw — Postgres
    # itself takes the literal value, not a URL. See issue #2.
    pg_pw_url = _url_quote(pg_pw)
    app_pw_url = _url_quote(app_pw)
    poll_pw_url = _url_quote(poll_pw)
    service_pw_url = _url_quote(
        config.get("service_user_password") or generate_db_password()
    )

    smtp_block = ""
    if config.get("smtp_configured"):
        smtp_block = f"""\
SMTP_HOST={config["smtp_host"]}
SMTP_PORT={config["smtp_port"]}
SMTP_USER={config.get("smtp_user", "")}
SMTP_PASSWORD={config.get("smtp_password", "")}
SMTP_USE_TLS={"true" if config.get("smtp_tls") else "false"}
SMTP_FROM_ADDRESS={config["smtp_from"]}"""
    else:
        smtp_block = """\
# Email can be configured in Settings under This installation
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
SMTP_USE_TLS=true
SMTP_FROM_ADDRESS=noreply@example.com"""

    content = f"""\
# ============================================================
# TOD Production Environment — generated by setup.py
# Generated: {ts}
# ============================================================

# --- Database ---
POSTGRES_DB={db}
POSTGRES_MEMORY_LIMIT={config.get("postgres_memory_limit", "512M")}
POSTGRES_USER=postgres
POSTGRES_PASSWORD={pg_pw}
TOD_INIT_SQL_PATH={INIT_SQL_RELATIVE}
DATABASE_URL=postgresql+asyncpg://postgres:{pg_pw_url}@postgres:5432/{db}
SYNC_DATABASE_URL=postgresql+psycopg2://postgres:{pg_pw_url}@postgres:5432/{db}
TOD_SERVICE_DATABASE_URL=postgresql+asyncpg://tod_service:{service_pw_url}@postgres:5432/{db}
APP_USER_DATABASE_URL=postgresql+asyncpg://app_user:{app_pw_url}@postgres:5432/{db}
POLLER_DATABASE_URL=postgres://poller_user:{poll_pw_url}@postgres:5432/{db}?sslmode=disable

# --- Security ---
JWT_SECRET_KEY={config["jwt_secret"]}
CREDENTIAL_ENCRYPTION_KEY={config["encryption_key"]}
WINBOX_WORKER_TOKEN={config.get("winbox_worker_token") or secrets.token_urlsafe(32)}

# --- OpenBao (KMS) ---
OPENBAO_ADDR=http://openbao:8200
OPENBAO_TOKEN={bao_credentials["OPENBAO_TOKEN"]}
BAO_UNSEAL_KEY={bao_credentials["BAO_UNSEAL_KEY"]}

# --- Admin Bootstrap ---
FIRST_ADMIN_EMAIL={config["admin_email"]}
FIRST_ADMIN_PASSWORD={config["admin_password"]}

# --- Email ---
{smtp_block}

# --- Web ---
APP_BASE_URL={config["app_base_url"]}
CORS_ORIGINS={config["cors_origins"]}

# --- Application ---
ENVIRONMENT=production
LOG_LEVEL=info
DEBUG=false
APP_NAME=TOD - The Other Dude
TOD_VERSION={config.get("tod_version", "latest")}

# --- SSH operator terminal ---
TOD_SSH_BIND={config.get("ssh_bind", "127.0.0.1")}
TOD_SSH_PORT={config.get("ssh_port", 2222)}

# --- Storage ---
GIT_STORE_PATH=/data/git-store
FIRMWARE_CACHE_DIR=/data/firmware-cache
WIREGUARD_CONFIG_PATH=/data/wireguard
WIREGUARD_GATEWAY=wireguard
CONFIG_RETENTION_DAYS=90

# --- Redis & NATS ---
REDIS_URL=redis://redis:6379/0
NATS_API_PASSWORD=n{secrets.token_urlsafe(32)}
NATS_POLLER_PASSWORD=n{secrets.token_urlsafe(32)}

# --- Poller ---
POLL_INTERVAL_SECONDS=60
CONNECTION_TIMEOUT_SECONDS=10
COMMAND_TIMEOUT_SECONDS=30

# --- Remote Access ---
TUNNEL_PORT_MIN=49000
TUNNEL_PORT_MAX=49100
TUNNEL_IDLE_TIMEOUT=300
SSH_RELAY_PORT=8080
SSH_IDLE_TIMEOUT=900

# --- Config Backup ---
CONFIG_BACKUP_INTERVAL=21600
CONFIG_BACKUP_MAX_CONCURRENT=10

# --- Telemetry ---
# Record of the setup diagnostics choice and its destination.
TELEMETRY_ENABLED={"true" if config.get("telemetry_enabled") else "false"}
TELEMETRY_COLLECTOR_URL={_TELEMETRY_COLLECTOR}
"""

    _write_private(ENV_PROD, content.encode())
    ok(f"Wrote {ENV_PROD.name}")


def write_init_sql_prod(config: dict) -> None:
    """Generate init-postgres-prod.sql with production passwords."""
    app_pw = config["app_user_password"]
    poll_pw = config["poller_user_password"]
    db = config["postgres_db"]

    # These two role passwords are generated with token_urlsafe, never supplied
    # by the operator. Reject other formats before writing the bootstrap SQL.
    if db != "tod" or not all(
        re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in (app_pw, poll_pw)
    ):
        raise ValueError("Invalid production bootstrap parameters")
    content = f"""\
-- Production database init — generated by setup.py
-- Passwords match those in .env.prod

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user WITH LOGIN PASSWORD $pw${app_pw}$pw$ NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE {db} TO app_user;
GRANT USAGE ON SCHEMA public TO app_user;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'poller_user') THEN
        CREATE ROLE poller_user WITH LOGIN PASSWORD $pw${poll_pw}$pw$ NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE {db} TO poller_user;
GRANT USAGE ON SCHEMA public TO poller_user;
"""

    # The directory is private to the installer. Docker mounts only the
    # individual file, so the image-specific postgres UID can read it.
    parent = INIT_SQL_PROD.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if parent.is_symlink() or parent.stat().st_uid != os.geteuid():
        raise PermissionError(f"Expected installer-owned directory: {parent}")
    parent.chmod(0o700)
    tmp = tempfile.NamedTemporaryFile(
        dir=parent, mode="w", encoding="utf-8", delete=False
    )
    temp_path = pathlib.Path(tmp.name)
    try:
        with tmp:
            tmp.write(content)
        temp_path.chmod(0o644)
        temp_path.replace(INIT_SQL_PROD)
    finally:
        temp_path.unlink(missing_ok=True)
    ok(f"Wrote {INIT_SQL_PROD.name}")


# ── Data directory setup ─────────────────────────────────────────────────────

# UID 1001 = appuser inside the API container
APPUSER_UID = 1001

# Directories the API container writes to (as appuser)
API_WRITABLE_DIRS = [
    "docker-data/git-store",
    "docker-data/firmware-cache",
]

# WireGuard uses PUID 1000. The API runs under GID 1001. Inherit the API
# group for new configuration files without opening the directory to others.
WIREGUARD_UID = 1000
WIREGUARD_MODES = {
    "docker-data/wireguard": 0o710,  # API may traverse to wg_confs.
    "docker-data/wireguard/wg_confs": 0o2770,
}

# Directories that just need to exist (owned by their respective containers)
DATA_DIRS = [
    "docker-data/postgres",
    "docker-data/redis",
    "docker-data/nats",
    "docker-data/wireguard/custom-cont-init.d",
]


def create_data_dirs() -> None:
    """Create bind mount sources before Docker can create them as root."""
    section("Preparing Data Directories")

    # Create all directories
    for d in [*WIREGUARD_MODES, *DATA_DIRS, *API_WRITABLE_DIRS]:
        path = PROJECT_ROOT / d
        if path.resolve() != PROJECT_ROOT.resolve() / d:
            raise PermissionError("Refusing symlink in data directory")
        mode = 0o700 if d in WIREGUARD_MODES else 0o777
        path.mkdir(mode=mode, parents=True, exist_ok=True)

    write_forwarding_script()


def prepare_restore_dirs(init_sql: str) -> None:
    """Create mount sources without installer passwords or privileged prompts."""
    create_data_dirs()
    sql = PROJECT_ROOT / (init_sql or "scripts/init-postgres-prod.sql")
    if sql in (INIT_SQL_PROD, PROJECT_ROOT / "scripts/init-postgres-prod.sql"):
        if sql.resolve() != sql:
            raise PermissionError("Unexpected symlink in PostgreSQL init path")
        sql.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not sql.exists():
            # The archive supplies roles. An absent bind source becomes a directory.
            with sql.open("x", encoding="utf-8") as out:
                out.write("-- Roles restored from globals.sql\n")
            sql.chmod(0o644)
    if not sql.is_file():
        raise FileNotFoundError(f"Expected PostgreSQL init file: {sql}")


def prepare_data_dirs() -> None:
    """Create data directories with correct ownership and permissions."""
    create_data_dirs()
    # Set ownership for API-writable dirs (appuser uid 1001)
    for d in API_WRITABLE_DIRS:
        path = PROJECT_ROOT / d
        try:
            os.chown(path, APPUSER_UID, APPUSER_UID)
            ok(f"{d} (owned by appuser)")
        except PermissionError:
            # Try with sudo
            try:
                _run_tool(
                    ["sudo", "chown", f"{APPUSER_UID}:{APPUSER_UID}", str(path)],
                    check=True,
                    timeout=10,
                )
                ok(f"{d} (owned by appuser via sudo)")
            except Exception:
                warn(f"{d} — could not set ownership, backups/firmware may fail")

    for d, mode in WIREGUARD_MODES.items():
        path = PROJECT_ROOT / d
        try:
            os.chown(path, WIREGUARD_UID, APPUSER_UID)
            path.chmod(mode)
        except PermissionError:
            # Restrict the directory only. Preserve existing file modes.
            _run_tool(
                ["sudo", "chown", f"{WIREGUARD_UID}:{APPUSER_UID}", str(path)],
                check=True,
                timeout=10,
            )
            _run_tool(
                ["sudo", "chmod", format(mode, "o"), str(path)], check=True, timeout=10
            )
        ok(f"{d} (WireGuard owner and API group)")

    ok("Data directories ready")


def write_forwarding_script() -> None:
    # Create/update WireGuard forwarding init script (always overwrite for isolation rules)
    fwd_script = (
        PROJECT_ROOT / "docker-data/wireguard/custom-cont-init.d/10-forwarding.sh"
    )
    if fwd_script.is_symlink():
        raise PermissionError("Unexpected WireGuard script symlink")
    fwd_script.write_text("""\
#!/bin/sh
# Enable forwarding between Docker network and WireGuard tunnel
# Idempotent: check before adding to prevent duplicates on restart
# Allow Docker→VPN (poller/API reaching devices)
iptables -C FORWARD -i eth0 -o wg0 -j ACCEPT 2>/dev/null || iptables -A FORWARD -i eth0 -o wg0 -j ACCEPT
# Allow replies from devices to connections the poller/API opened
iptables -C FORWARD -i wg0 -o eth0 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null || iptables -A FORWARD -i wg0 -o eth0 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
# Block new VPN→Docker and VPN→anywhere connections (devices never call in)
iptables -C FORWARD -i wg0 -o eth0 -j DROP 2>/dev/null || iptables -A FORWARD -i wg0 -o eth0 -j DROP

# Block cross-subnet traffic on wg0 (tenant isolation)
# Peers in 10.10.1.0/24 cannot reach peers in 10.10.2.0/24
iptables -C FORWARD -i wg0 -o wg0 -j DROP 2>/dev/null || iptables -A FORWARD -i wg0 -o wg0 -j DROP

# Deny unrecognized output links too. The image installs verified
# collector exceptions ahead of this fallback only when explicitly enabled.
iptables -C FORWARD -i wg0 -j DROP 2>/dev/null || iptables -A FORWARD -i wg0 -j DROP

# Block IPv6 forwarding on wg0 (prevent link-local bypass)
ip6tables -C FORWARD -i wg0 -j DROP 2>/dev/null || ip6tables -A FORWARD -i wg0 -j DROP

# NAT for return traffic — per-tenant SNAT rules applied by wg-reload watcher

echo "WireGuard forwarding and tenant isolation rules applied"
""")
    fwd_script.chmod(0o755)
    ok("WireGuard forwarding init script created")


# ── Docker operations ────────────────────────────────────────────────────────


def run_compose(
    *args,
    check: bool = True,
    capture: bool = False,
    timeout: int = 600,
    collector: bool = False,
) -> subprocess.CompletedProcess:
    """Run a docker compose command with the prod overlay."""
    cmd = COMPOSE_CMD + ["--env-file", str(ENV_PROD)]
    if collector:
        cmd.extend(
            [
                "-f",
                COLLECTOR_OVERLAY,
                "--env-file",
                str(PROJECT_ROOT / COLLECTOR_ENV),
                "--profile",
                "collector",
            ]
        )
    cmd.extend(args)
    return _run_tool(
        cmd,
        capture_output=capture,
        text=True,
        timeout=timeout,
        check=check,
        cwd=PROJECT_ROOT,
    )


# ── Optional collector ──────────────────────────────────────────────────────

COLLECTOR_ENV = ".env.collector"
COLLECTOR_GRANTS = "docker-data/collector/collector-grants.conf"
COLLECTOR_OVERLAY = "docker-compose.collector.yml"
COLLECTOR_SERVICES = ("nats", "nats-ready", "api", "collector")
COLLECTOR_PORTS = {
    514: "Syslog",
    162: "SNMP traps",
    2055: "NetFlow/IPFIX",
    6343: "sFlow",
}


class CollectorError(RuntimeError):
    """A collector setup error safe to print without Compose output."""


def collector_bind_error(value: str) -> str | None:
    try:
        addr = ipaddress.IPv4Address(value)
        if (
            addr.is_private
            and not addr.is_reserved
            and not addr.is_link_local
            and not addr.is_multicast
            and addr.packed[0] != 0
        ):
            return None
    except ValueError:
        pass
    return "Enter one private IPv4 address on this server. Use loopback only for local tests."


def collector_prompt() -> str:
    info("Use a restricted server interface reachable by the senders.")
    info("Allow UDP only from trusted devices. Setup leaves firewall rules unchanged.")
    return ask("Collector IPv4 address", required=True, validate=collector_bind_error)


def collector_summary(address: str) -> None:
    ports = ", ".join(f"{label} {port}" for port, label in COLLECTOR_PORTS.items())
    info(f"Collector on {address} · UDP · {ports}")


def wizard_collector(config: dict, args: argparse.Namespace) -> None:
    address = args.collector_ip
    if not address:
        if args.non_interactive:
            return
        section("Collector (optional)")
        if not ask_yes_no("Receive syslog, SNMP traps and traffic flows?"):
            return
        address = collector_prompt()
    if error := collector_bind_error(address):
        raise SystemExit(error)
    collector_summary(address)
    config["collector_ip"] = address


def _collector_settings(address: str, password: str) -> str:
    # The second Compose env file is private to the launcher. Only NATS and
    # the collector receive the password. Follow the poller tag on upgrades.
    return (
        f"COLLECTOR_HOST_IP={address}\n"
        f"NATS_COLLECTOR_PASSWORD={password}\n"
        f"COLLECTOR_GRANTS_FILE=./{COLLECTOR_GRANTS}\n"
        "COLLECTOR_IMAGE=ghcr.io/theotherdude-net/tod/poller:${TOD_VERSION:?Missing TOD_VERSION}\n"
    )


def _saved_collector_ip() -> str | None:
    # Refuse shell overrides and manual configurations before any restart.
    names = {
        "COLLECTOR_HOST_IP",
        "NATS_COLLECTOR_PASSWORD",
        "COLLECTOR_IMAGE",
        "COLLECTOR_GRANTS_FILE",
        "TOD_COLLECTOR",
    }
    if names.intersection(os.environ) or any(
        line.strip().removeprefix("export ").partition("=")[0].strip() in names
        for line in ENV_PROD.read_text().splitlines()
    ):
        raise CollectorError(
            "Existing collector settings found in the shell or .env.prod. Review them first."
        )
    settings = PROJECT_ROOT / COLLECTOR_ENV
    grants = PROJECT_ROOT / COLLECTOR_GRANTS
    if settings.is_symlink() or grants.resolve() != grants or grants.is_symlink():
        raise CollectorError("Check the collector paths. Symlinks are not supported.")
    if not settings.exists():
        if grants.exists():
            raise CollectorError(
                "Found existing grants without .env.collector. Restore its matching settings."
            )
        return None
    meta = settings.stat()
    if (
        not settings.is_file()
        or meta.st_mode & 0o077
        or meta.st_size > 1024
        or meta.st_nlink != 1
        or meta.st_uid != os.getuid()
    ):
        raise CollectorError(
            "Use the installer's private .env.collector file with mode 600."
        )
    content = settings.read_text()
    fields = dict(line.split("=", 1) for line in content.splitlines() if "=" in line)
    address = fields.get("COLLECTOR_HOST_IP", "")
    password = fields.get("NATS_COLLECTOR_PASSWORD", "")
    if (
        collector_bind_error(address)
        or not re.fullmatch(r"n[\w-]{43}", password, re.ASCII)
        or content != _collector_settings(address, password)
    ):
        raise CollectorError(
            "Unrecognized .env.collector. Keep manual collector settings separate."
        )
    if (
        not grants.is_file()
        or grants.stat().st_nlink != 1
        or grants.parent.stat().st_mode & 0o077
    ):
        raise CollectorError(
            "Check the existing collector grants and private directory. Restore missing grants from backup."
        )
    return address


def prepare_collector(address: str) -> None:
    if error := collector_bind_error(address):
        raise CollectorError(error)
    saved = _saved_collector_ip()
    if saved:
        if saved != address:
            raise CollectorError("The saved collector uses another address.")
        return
    for port, label in COLLECTOR_PORTS.items():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind((address, port))
        except PermissionError:
            if port >= 1024:
                raise
            # Docker can publish privileged ports for a non-root installer.
            info(f"Docker will check {label} on UDP {port}.")
        except OSError:
            raise CollectorError(
                f"Cannot bind {label} on {address} UDP {port}. Check the interface and port."
            ) from None
    starter = (
        PROJECT_ROOT / "infrastructure/helm/files/collector-grants.conf"
    ).read_bytes()
    grants = PROJECT_ROOT / COLLECTOR_GRANTS
    grants.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if grants.parent.stat().st_mode & 0o077:
        raise CollectorError("Use mode 700 for the private collector directory.")
    # NATS needs read access to the individual bind mount. Keep its parent private.
    with grants.open("xb") as out:
        out.write(starter)
        os.fchmod(out.fileno(), 0o644)
    try:
        settings = _collector_settings(address, "n" + secrets.token_urlsafe(32))
        _write_private(
            PROJECT_ROOT / COLLECTOR_ENV, settings.encode(), create_only=True
        )
    except OSError:
        grants.unlink()
        raise


def collector_next_steps() -> None:
    info("Open Settings → Connected services → Logs, traps and flows.")
    info("Assign each sender, then refresh broker permissions to store events.")
    info(
        "Keep .env.collector and the collector profile on future starts. See docs/10/collector.md."
    )


def collector_services(managed: bool) -> set[str]:
    """Limit add-on setup to this directory's standard production stack."""
    result = run_compose(
        "ps",
        "--all",
        "--format",
        "{{.Service}} {{.State}} {{.ID}}",
        collector=managed,
        capture=True,
        timeout=20,
    )
    active = set()
    ids = {}
    for line in result.stdout.splitlines():
        name, state, container = line.split()
        if name in (*COLLECTOR_SERVICES, "poller"):
            if name in ids:
                raise CollectorError(
                    "Use the manual procedure for a scaled installation."
                )
            ids[name] = container
            if state == "running":
                active.add(name)
    # A failed start may have stopped the broker or API. Keep the original poller as an anchor.
    if "poller" not in active or (
        not managed and not {"api", "nats", "nats-ready"} <= active
    ):
        raise CollectorError(
            "Run this command in the directory of a running V10 production installation."
        )
    if "collector" in ids and not managed:
        raise CollectorError(
            "A collector already exists. Keep its current launch settings."
        )

    # Compare local image IDs as well as tags. Adding collection must never
    # implicitly upgrade a running server or drop another Compose overlay.
    model = json.loads(
        run_compose(
            "config", "--format", "json", collector=managed, capture=True, timeout=20
        ).stdout
    )["services"]
    images = [model[name]["image"] for name in ids]
    local = _run_tool(
        ["docker", "image", "inspect", "--format", "{{.Id}}", *images],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    ).stdout.splitlines()
    containers = _run_tool(
        [
            "docker",
            "inspect",
            "--format",
            '{{.Image}} {{index .Config.Labels "com.docker.compose.project.config_files"}}',
            *ids.values(),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    ).stdout.splitlines()
    base = [str(PROJECT_ROOT / name) for name in (COMPOSE_BASE, COMPOSE_PROD)]
    supported = [base, base + [str(PROJECT_ROOT / COMPOSE_BUILD_OVERRIDE)]]
    if managed:
        supported += [
            files + [str(PROJECT_ROOT / COLLECTOR_OVERLAY)] for files in supported
        ]
    if len(local) != len(ids) or len(containers) != len(ids):
        raise CollectorError("Could not confirm the current service images.")
    for service, expected, row in zip(ids, local, containers):
        current, _, paths = row.partition(" ")
        files = paths.split(",")
        if (
            managed
            and service in {"api", "nats", "collector"}
            and files in supported[:2]
        ):
            # A base-only restart can leave a running collector without its broker or API support.
            active.discard(service)
        if current != expected or files not in supported:
            raise CollectorError(
                "Images or Compose files differ from this installation. See docs/10/collector.md."
            )
    return active


def add_collector() -> int:
    """Add the local collector without running any fresh-install step."""
    if not ENV_PROD.is_file() or ENV_PROD.is_symlink():
        fail("Run python3 setup.py --collector beside the existing .env.prod.")
        return 1
    section("Add the collector")
    try:
        saved = _saved_collector_ip()
        active = collector_services(bool(saved))
        if not saved and "collector" in active:
            raise CollectorError("The existing collector is managed separately.")
        address = saved or collector_prompt()
        collector_summary(address)
        if saved and set(COLLECTOR_SERVICES) <= active:
            ok("Collector already running. No services changed.")
            collector_next_steps()
            return 0
        info(
            "This may restart NATS, its readiness check and the API. Expect a short interruption."
        )
        if not ask_yes_no("Start the collector with these settings?"):
            info("Cancelled. No changes made.")
            return 0
        prepare_collector(address)
        run_compose("config", "--quiet", collector=True, capture=True, timeout=30)
        run_compose(
            "up",
            "-d",
            "--no-deps",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "120",
            *COLLECTOR_SERVICES,
            collector=True,
            capture=True,
            timeout=150,
        )
        running = run_compose(
            "ps",
            "--status",
            "running",
            "--services",
            collector=True,
            capture=True,
            timeout=20,
        )
        if not set(COLLECTOR_SERVICES) <= set(running.stdout.splitlines()):
            raise CollectorError(
                "Check the API, NATS and collector status before continuing."
            )
    except CollectorError as exc:
        fail(str(exc))
        return 1
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        fail(
            "Check Docker, the local images and configuration. Inspect service status before retrying python3 setup.py --collector."
        )
        return 1
    ok("Collector running.")
    collector_next_steps()
    return 0


class OpenBaoHealthError(RuntimeError):
    """Safe to display without Docker output."""


def _wait_for_openbao() -> None:
    """Wait for readiness without retrying any credential operations."""
    start = time.monotonic()
    deadline = start + OPENBAO_HEALTH_TIMEOUT
    report_at = start + 30
    state = "starting"
    info(f"Waiting for OpenBao health (up to {OPENBAO_HEALTH_TIMEOUT}s)...")
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            result = _run_tool(
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{.State.Status}} {{.State.Health.Status}}",
                    "tod_openbao",
                ],
                capture_output=True,
                text=True,
                timeout=min(10, remaining),
            )
        except subprocess.TimeoutExpired:
            state = "Docker inspection timed out"
        else:
            status = result.stdout.strip() if result.returncode == 0 else ""
            if status == "running healthy":
                return
            if status.startswith(("dead ", "exited ")):
                raise OpenBaoHealthError("OpenBao stopped before becoming healthy")
            state = (
                status
                if status in ("running starting", "running unhealthy")
                else "waiting for Docker"
            )
        now = time.monotonic()
        if now >= report_at and now < deadline:
            info(f"Still waiting for OpenBao after {int(now - start)}s ({state})")
            report_at = now + 30
        time.sleep(max(0, min(2, deadline - now)))
    raise OpenBaoHealthError(
        f"OpenBao not ready after {OPENBAO_HEALTH_TIMEOUT}s ({state})"
    )


def _finish_openbao_bootstrap() -> None:
    """Consume a pending handoff only after confirming a restart with the saved key."""
    handoff = "/run/tod-bootstrap/init.json"
    execute = ("exec", "-T", "openbao")
    content = ENV_PROD.read_text()
    credentials = {}
    for name in ("OPENBAO_TOKEN", "BAO_UNSEAL_KEY"):
        values = re.findall(rf"^{name}=(.*)$", content, re.MULTILINE)
        if len(values) != 1 or not values[0]:
            raise ValueError("Missing or ambiguous credential field")
        credentials[name] = values[0]

    placeholder = "PLACEHOLDER_RUN_SETUP"
    if placeholder not in credentials.values():
        # A previous run may have persisted the pair but failed during cleanup.
        pending = run_compose(
            *execute, "test", "-f", handoff, check=False, capture=True, timeout=30
        )
        if pending.returncode == 1:
            return
        pending.check_returncode()

    result = run_compose(*execute, "cat", handoff, capture=True, timeout=30)
    payload = json.loads(result.stdout)
    keys = payload["unseal_keys_b64"]
    token = payload["root_token"]
    if (
        not isinstance(keys, list)
        or len(keys) != 1
        or not isinstance(keys[0], str)
        or len(base64.b64decode(keys[0], validate=True)) not in (32, 33)
        or not isinstance(token, str)
        or token == placeholder
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", token)
    ):
        raise ValueError("Invalid bootstrap payload")

    for name, value in (("OPENBAO_TOKEN", token), ("BAO_UNSEAL_KEY", keys[0])):
        if credentials[name] not in (placeholder, value):
            raise ValueError("Retained credentials disagree with bootstrap payload")
        content = re.sub(
            rf"^{name}=.*$", f"{name}={value}", content, flags=re.MULTILINE
        )
    _write_private(ENV_PROD, content.encode())
    run_compose(
        "up",
        "-d",
        "--force-recreate",
        "--no-deps",
        "openbao",
        capture=True,
        timeout=180,
    )
    _wait_for_openbao()
    run_compose(*execute, "rm", "-f", handoff, capture=True, timeout=30)


def bootstrap_openbao(config: dict) -> bool:
    """Start OpenBao without exposing bootstrap credentials in logs or telemetry."""
    config.pop("openbao_error", None)
    section("OpenBao Bootstrap")
    info("Starting PostgreSQL and OpenBao containers...")
    try:
        run_compose("up", "-d", "postgres", "openbao", capture=True)
    except (OSError, subprocess.SubprocessError, UnicodeError) as e:
        config["openbao_error"] = (
            f"Starting OpenBao containers failed ({type(e).__name__})"
        )
        fail("Failed to start OpenBao containers.")
        return False

    try:
        _wait_for_openbao()
        _finish_openbao_bootstrap()
    except OpenBaoHealthError as error:
        config["openbao_error"] = str(error)
        fail(config["openbao_error"])
        return False
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        config["openbao_error"] = (
            "Could not verify or complete the OpenBao credential handoff"
        )
        fail(config["openbao_error"])
        return False
    ok("OpenBao is healthy and credentials are saved in .env.prod")
    return True


APP_IMAGES = ("api", "poller", "frontend", "winbox-worker", "terminal")


def retry_stage(config: dict, stage: str) -> bool:
    warn("Keep .env.prod and all volumes. Do not replace settings.")
    if not config.get("interactive"):
        return False
    info("Fix the error in another terminal before retrying.")
    return ask_yes_no(f"Retry {stage} with the same settings?")


def image_recovery(config: dict) -> None:
    """Only valid after the OpenBao handoff and before the first stack start."""
    compose = " ".join(COMPOSE_CMD) + " --env-file .env.prod"
    action = "build" if config.get("build_mode") == "source" else "pull"
    info("After fixing the error, run this from the same installation directory.")
    info(f"  {compose} --parallel 1 {action} {' '.join(APP_IMAGES)}")
    info("Only after that succeeds, start TOD.")
    info(f"  {compose} up -d")
    info(
        "Run python3 setup.py and choose Check services. Finish HTTPS before signing in."
    )
    if config.get("proxy_configured"):
        info("Review and activate the saved proxy draft manually.")
    if config.get("collector_ip"):
        info("After TOD starts, use python3 setup.py --collector to add the collector.")


def pull_images() -> bool:
    """Pull pre-built images from GHCR."""
    section("Pulling Images")
    info("Downloading pre-built images from GitHub Container Registry...")
    print()

    for i, service in enumerate(APP_IMAGES, 1):
        info(f"[{i}/{len(APP_IMAGES)}] Pulling {service}...")
        try:
            run_compose("pull", service, timeout=600)
            ok(f"{service} pulled successfully")
        except subprocess.CalledProcessError:
            fail(f"Failed to pull {service}")
            print()
            warn("Check your internet connection and that the image exists.")
            return False
        except subprocess.TimeoutExpired:
            fail(f"Pull of {service} timed out (10 min)")
            return False

    print()
    ok("All images ready")
    return True


def build_images() -> bool:
    """Build Docker images one at a time to avoid OOM."""
    section("Building Images")
    info("Building images sequentially to avoid memory issues...")
    print()

    for i, service in enumerate(APP_IMAGES, 1):
        info(f"[{i}/{len(APP_IMAGES)}] Building {service}...")
        try:
            run_compose("build", service, timeout=900)
            ok(f"{service} built successfully")
        except subprocess.CalledProcessError:
            fail(f"Failed to build {service}")
            print()
            return False
        except subprocess.TimeoutExpired:
            fail(f"Build of {service} timed out (15 min)")
            return False

    print()
    ok("All images built successfully")
    return True


def start_stack(collector_ip: str | None = None) -> bool:
    """Start the full stack."""
    section("Starting Stack")
    info("Bringing up all services...")

    try:
        if collector_ip:
            prepare_collector(collector_ip)
            run_compose("config", "--quiet", collector=True, capture=True, timeout=30)
        run_compose("up", "-d", collector=bool(collector_ip))
        ok("Stack started")
        return True
    except CollectorError as exc:
        fail(str(exc))
        return False
    except (OSError, ValueError, subprocess.SubprocessError):
        fail(
            "Failed to start stack. Check the local images, port bindings and configuration."
        )
        return False


def health_check(config: dict) -> bool:
    """Poll service health for up to 60 seconds."""
    section("Health Check")
    info("Checking service health (up to 60s)...")
    print()

    services = [
        ("tod_postgres", "PostgreSQL"),
        ("tod_redis", "Redis"),
        ("tod_nats", "NATS"),
        ("tod_openbao", "OpenBao"),
        ("tod_api", "API"),
        ("tod_poller", "Poller"),
        ("tod_frontend", "Frontend"),
        ("tod_terminal", "SSH terminal"),
        ("tod_winbox_worker", "WinBox Worker"),
    ]

    if config.get("collector_ip"):
        try:
            result = run_compose(
                "ps", "-q", "collector", collector=True, capture=True, timeout=15
            )
            if not result.stdout.strip():
                fail("The collector did not start. Check its port bindings and logs.")
                return False
            services.append((result.stdout.strip(), "Collector"))
        except (OSError, subprocess.SubprocessError):
            fail("Could not check collector status.")
            return False
    deadline = time.time() + 60
    pending = dict(services)
    last_waiting_msg = 0

    while pending and time.time() < deadline:
        for container, label in list(pending.items()):
            try:
                result = _run_tool(
                    [
                        "docker",
                        "inspect",
                        "--format",
                        "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
                        container,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                status = result.stdout.strip()
                if status in ("healthy", "running"):
                    ok(f"{label}: {status}")
                    del pending[container]
            except Exception:
                pass

        if pending:
            now = time.time()
            remaining = int(deadline - now)
            if now - last_waiting_msg >= 10:
                waiting_names = ", ".join(label for _, label in pending.items())
                info(f"Waiting for: {waiting_names} ({remaining}s remaining)")
                last_waiting_msg = now
            time.sleep(3)

    for container, label in pending.items():
        fail(f"{label}: not healthy")
        info(
            f"  Check logs: docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod logs {container.removeprefix('tod_').replace('_', '-')}"
        )

    if pending:
        warn(
            "Check the logs above. Run python3 setup.py and choose Check services to retry."
        )
        return False
    ok("All checked services are running.")
    if not config.get("maintenance"):
        first_sign_in(config)
    return True


def first_sign_in(config: dict) -> None:
    url = config["app_base_url"]
    if url.startswith("https://"):
        if config.get("interactive") and config.get("caddy_setup"):
            from scripts import setup_caddy

            try:
                backup = setup_caddy.activate(
                    _run_tool, config["domain"].lower(), config["caddy_setup"]
                )
                ok(f"Caddy reloaded. Original Caddyfile saved to {backup}.")
                info("A new certificate may take a few minutes.")
            except setup_caddy.CaddyError as error:
                warn(str(error))
                info(f"Review the draft: {config['proxy_path']}")
        elif config.get("proxy_configured"):
            info(f"Review and activate the draft first: {config['proxy_path']}")
        ready = False
        if config.get("interactive") and ask_yes_no(
            f"Test HTTPS at {url} from this server now?"
        ):
            ready = test_configured_https(url, config.get("tod_version"))
        if not ready:
            info(
                "Before signing in, verify HTTPS. Run python3 setup.py and choose Test HTTPS."
            )
    section("First sign-in")
    info(f"Open {url} and enter {config['admin_email']}.")
    if config.get("admin_password_generated"):
        info("Find FIRST_ADMIN_PASSWORD in the protected .env.prod file.")
    else:
        info("Use the administrator password you entered.")
    info("Choose “First time signing in, or no Secret Key?” and sign in.")
    info("In the browser, choose Create my Secret Key.")
    info(
        "Save the Emergency Kit, check the box and choose I Have Saved My Emergency Kit."
    )
    info("Change your password in Settings and back up .env.prod privately.")
    if not config.get("smtp_configured"):
        info("Add email in Settings → This installation → System email.")
    if config.get("collector_ip"):
        collector_next_steps()


# ── Main ─────────────────────────────────────────────────────────────────────


def _timed(telem: SetupTelemetry, step_name: str, func, *args, **kwargs):
    """Run func, emit a telemetry event with timing. Returns func's result."""
    t0 = time.monotonic()
    try:
        result = func(*args, **kwargs)
        duration_ms = int((time.monotonic() - t0) * 1000)
        telem.step(step_name, "success", duration_ms=duration_ms)
        return result
    except Exception as e:
        duration_ms = int((time.monotonic() - t0) * 1000)
        telem.step(
            step_name,
            "failure",
            duration_ms=duration_ms,
            error_message=str(e),
            error_code=type(e).__name__,
        )
        raise


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="TOD Production Setup Wizard",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Skip all prompts, use defaults + provided flags",
    )
    parser.add_argument(
        "--collector",
        action="store_true",
        help="Add only the collector to a running production installation",
    )
    parser.add_argument(
        "--collector-ip",
        help="Opt in on a fresh installation with one private host IPv4 address",
    )
    parser.add_argument(
        "--database-profile",
        choices=DATABASE_PROFILES,
        help="PostgreSQL limit: compact (512 MiB, default), standard (1 GiB), large (2 GiB). Keeps existing limits if omitted.",
    )
    database = parser.add_mutually_exclusive_group()
    database.add_argument(
        "--generate-postgres-password",
        action="store_true",
        help="Generate the database password locally on a fresh unattended install",
    )
    database.add_argument(
        "--postgres-password",
        type=str,
        default=None,
        help="PostgreSQL superuser password",
    )
    parser.add_argument(
        "--admin-email",
        type=str,
        default=None,
        help="Admin email (default: admin@the-other-dude.dev)",
    )
    parser.add_argument(
        "--admin-password",
        type=str,
        default=None,
        help="Admin password (auto-generated if not provided)",
    )
    parser.add_argument(
        "--domain",
        type=str,
        default=None,
        help="Production domain (e.g. tod.example.com)",
    )
    parser.add_argument(
        "--smtp-host",
        type=str,
        default=None,
        help="SMTP host (skip email config if not provided)",
    )
    parser.add_argument(
        "--smtp-port", type=str, default=None, help="SMTP port (default: 587)"
    )
    parser.add_argument("--smtp-user", type=str, default=None, help="SMTP username")
    parser.add_argument("--smtp-password", type=str, default=None, help="SMTP password")
    parser.add_argument("--smtp-from", type=str, default=None, help="SMTP from address")
    parser.add_argument(
        "--smtp-tls",
        action="store_true",
        default=False,
        help="Use TLS for SMTP (default: true in non-interactive)",
    )
    parser.add_argument(
        "--no-smtp-tls", action="store_true", default=False, help="Disable TLS for SMTP"
    )
    parser.add_argument(
        "--no-https",
        action="store_true",
        default=False,
        help="Use unencrypted HTTP for isolated lab testing only",
    )
    parser.add_argument(
        "--proxy",
        type=str,
        default=None,
        help="Generate a proxy draft only: caddy, nginx, apache, haproxy, traefik, skip",
    )
    parser.add_argument(
        "--telemetry",
        action="store_true",
        default=False,
        help="Send setup diagnostics during unattended installation",
    )
    parser.add_argument(
        "--no-telemetry",
        action="store_true",
        default=False,
        help="Skip setup diagnostics even if --telemetry is present",
    )
    parser.add_argument(
        "--build-mode",
        type=str,
        default=None,
        choices=["prebuilt", "source"],
        help="Image source: prebuilt (pull from GHCR) or source (compile locally)",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        default=False,
        help="Auto-confirm summary (don't prompt for confirmation)",
    )
    return parser


def main() -> int:
    # Parse CLI arguments
    parser = _build_parser()
    parser.add_argument(
        "--ssh-bind",
        default="127.0.0.1",
        help="Operator terminal loopback or private host IPv4",
    )
    parser.add_argument("--ssh-port", default="2222", help="Operator terminal TCP port")
    args = parser.parse_args()
    if args.collector:
        if sys.argv[1:] != ["--collector"]:
            parser.error(
                "Use --collector on its own to preserve the existing installation."
            )
        return add_collector()
    if args.collector_ip is not None and (not args.collector_ip or ENV_PROD.exists()):
        parser.error(
            "Use --collector-ip with an address on a new installation. For an existing one, use --collector."
        )
    if collector_file_present() and (args.non_interactive or not ENV_PROD.exists()):
        parser.error(
            "Found .env.collector. Use --collector to check it or follow the upgrade guide."
        )
    if args.generate_postgres_password and (
        not args.non_interactive or ENV_PROD.exists()
    ):
        parser.error(
            "--generate-postgres-password requires a fresh non-interactive installation"
        )

    # Graceful Ctrl+C
    env_written = False
    telem = SetupTelemetry()
    setup_start = time.monotonic()

    def handle_sigint(sig, frame):
        nonlocal env_written
        telem.step(
            "setup_total",
            "failure",
            duration_ms=int((time.monotonic() - setup_start) * 1000),
            error_message="User cancelled (SIGINT)",
        )
        print()
        if not env_written:
            info("Aborted before writing .env.prod.")
        else:
            warn(f".env.prod was already written to {ENV_PROD}")
            info(
                "OpenBao tokens may still be placeholders if bootstrap didn't complete."
            )
        sys.exit(1)

    signal.signal(signal.SIGINT, handle_sigint)

    os.chdir(PROJECT_ROOT)

    # Pre-flight
    if not preflight(args):
        telem.step("preflight", "failure")
        return 1
    if args.collector:
        return add_collector()
    if getattr(args, "maintenance", None) == "https":
        return 0 if saved_https() else 1
    if getattr(args, "maintenance", None) == "services":
        return 0 if check_services() else 1
    telem.step("preflight", "success")

    config: dict = {"interactive": not args.non_interactive}
    try:
        wizard_settings(config, telem, args)
        telem.step("wizard", "success")
    except Exception as e:
        telem.step(
            "wizard", "failure", error_message=str(e), error_code=type(e).__name__
        )
        raise

    # Summary
    if not show_summary(config, args):
        info("Setup cancelled.")
        telem.step(
            "setup_total",
            "failure",
            duration_ms=int((time.monotonic() - setup_start) * 1000),
            error_message="User cancelled at summary",
        )
        return 1

    # Write files and prepare directories
    section("Writing Configuration")
    try:
        if getattr(args, "backup", False):
            backup_environment()
        if config.get("proxy_choice"):
            save_proxy_draft(config, config["proxy_choice"])
        write_env_prod(config)
        env_written = True
        write_init_sql_prod(config)
        prepare_data_dirs()
        telem.step("write_config", "success")
    except Exception as e:
        telem.step(
            "write_config", "failure", error_message=str(e), error_code=type(e).__name__
        )
        raise

    # Build before bootstrapping either persistent service. Reuse locally
    # preloaded images on hosts without build resources or network access.
    for service in ("postgres", "redis", "openbao", "wireguard"):
        image = f"tod-local/{service}:{_read_version()}"
        while True:
            try:
                if _run_tool(
                    ["docker", "image", "inspect", image], capture_output=True
                ).returncode:
                    info(f"Building {service} from the pinned dependency recipe")
                    run_compose("build", service, timeout=3600)
                break
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                fail(
                    f"Dependency build failed for {service}. Check the Docker build log."
                )
                if not retry_stage(config, f"the {service} build"):
                    return 1

    # OpenBao
    t0 = time.monotonic()
    bao_ok = bootstrap_openbao(config)
    while not bao_ok and retry_stage(config, "OpenBao setup"):
        bao_ok = bootstrap_openbao(config)
    duration_ms = int((time.monotonic() - t0) * 1000)
    if bao_ok:
        telem.step("openbao_bootstrap", "success", duration_ms=duration_ms)
    else:
        telem.step(
            "openbao_bootstrap",
            "failure",
            duration_ms=duration_ms,
            error_message=config.get("openbao_error", "OpenBao bootstrap failed"),
        )
        telem.step(
            "setup_total",
            "failure",
            duration_ms=int((time.monotonic() - setup_start) * 1000),
            error_message="Aborted after OpenBao failure",
        )
        return 1

    # Build or Pull
    t0 = time.monotonic()
    source = config.get("build_mode") == "source"
    prepare_images = build_images if source else pull_images
    step_name = "build_images" if source else "pull_images"
    fail_msg = "Docker build failed" if source else "Image pull failed"
    images_ok = prepare_images()
    while not images_ok and retry_stage(
        config, "the image build" if source else "the image pull"
    ):
        images_ok = prepare_images()

    if not images_ok:
        duration_ms = int((time.monotonic() - t0) * 1000)
        telem.step(step_name, "failure", duration_ms=duration_ms)
        image_recovery(config)
        telem.step(
            "setup_total",
            "failure",
            duration_ms=int((time.monotonic() - setup_start) * 1000),
            error_message=fail_msg,
        )
        return 1
    duration_ms = int((time.monotonic() - t0) * 1000)
    telem.step(step_name, "success", duration_ms=duration_ms)

    # Start
    t0 = time.monotonic()
    if not start_stack(config.get("collector_ip")):
        duration_ms = int((time.monotonic() - t0) * 1000)
        telem.step("start_stack", "failure", duration_ms=duration_ms)
        telem.step(
            "setup_total",
            "failure",
            duration_ms=int((time.monotonic() - setup_start) * 1000),
            error_message="Stack failed to start",
        )
        return 1
    duration_ms = int((time.monotonic() - t0) * 1000)
    telem.step("start_stack", "success", duration_ms=duration_ms)

    # Health
    t0 = time.monotonic()
    healthy = health_check(config)
    duration_ms = int((time.monotonic() - t0) * 1000)
    outcome = "success" if healthy else "failure"
    telem.step("health_check", outcome, duration_ms=duration_ms)

    # Done
    total_ms = int((time.monotonic() - setup_start) * 1000)
    telem.step("setup_total", outcome, duration_ms=total_ms)

    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
