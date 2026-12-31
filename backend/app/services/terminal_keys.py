"""Only the forced terminal command receives a per-registration credential."""

import base64
import hashlib
import os
import re
from pathlib import Path
from uuid import UUID

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services.api_key_service import hash_key

ROOT = Path("/run/tod-terminal")
PREFIX = "mktp_terminal_"


def parse_public_key(value: str) -> tuple[str, str]:
    parts = value.strip().split()
    if (
        len(value.strip().splitlines()) != 1
        or len(parts) < 2
        or parts[0]
        not in {
            "ssh-ed25519",
            "ssh-rsa",
            "ecdsa-sha2-nistp256",
            "ecdsa-sha2-nistp384",
            "ecdsa-sha2-nistp521",
        }
    ):
        raise ValueError
    try:
        key = serialization.load_ssh_public_key(" ".join(parts[:2]).encode())
    except UnsupportedAlgorithm as exc:
        raise ValueError from exc
    if isinstance(key, rsa.RSAPublicKey) and key.key_size < 2048:
        raise ValueError
    canonical = key.public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    digest = hashlib.sha256(base64.b64decode(canonical.split()[1])).digest()
    return canonical.decode(), "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def public_path(fingerprint: str) -> Path:
    if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fingerprint):
        raise ValueError
    return ROOT / (fingerprint.replace("/", "_").replace("+", "-") + ".pub")


def publish(key_id: UUID, tenant: UUID, public: str, fingerprint: str, token: str, actions: bool):
    path = ROOT / str(key_id)
    command = f"/usr/local/bin/tod tui --bundled --server http://localhost --tenant {tenant} --key-file {path}"
    if actions:
        command += " --allow-alert-actions"
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        f.write(token)
    public_path(fingerprint).write_text(f'restrict,pty,command="{command}" {public}\n')


async def validate_terminal(token: str, method: str, path: str) -> dict | None:
    async with AdminAsyncSessionLocal() as db:
        row = (
            await db.execute(
                text("""
            SELECT k.user_id,k.tenant_id,u.role FROM terminal_keys k
            JOIN users u ON u.id=k.user_id
            WHERE k.token_hash=:digest AND u.is_active
            AND (u.tenant_id=k.tenant_id OR u.role='super_admin')
        """),
                {"digest": hash_key(token)},
            )
        ).one_or_none()
    if not row or row.role not in {"super_admin", "tenant_admin", "operator", "viewer"}:
        return None
    prefix = f"/api/tenants/{row.tenant_id}/"
    if not path.startswith(prefix):
        return None
    endpoint = path[len(prefix) :]
    scopes = ["devices:read", "alerts:read"]
    if method == "GET":
        if row.role != "viewer" and re.fullmatch(
            r"templates|devices/[a-f0-9-]+/config(?:-history|/backups)", endpoint
        ):
            scopes.append("config:read")
        if endpoint == "telemetry/events":
            # Every signed-in role may read stored logs in the web app. Same here.
            scopes.append("logs:read")
        if endpoint == "flows/top":
            # Top talkers are open to every signed-in role in the web app too.
            scopes.append("flows:read")
    elif method == "POST" and endpoint == "evidence/search":
        pass
    elif (
        method == "POST"
        and row.role != "viewer"
        and re.fullmatch(r"alerts/[a-f0-9-]+/(acknowledge|silence)", endpoint)
    ):
        scopes.append("alerts:write")
    else:
        return None
    return {"tenant_id": row.tenant_id, "user_id": row.user_id, "scopes": scopes}
