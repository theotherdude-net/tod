"""One operator-requested readiness check shared with the stdlib-only installer."""

import asyncio
import http.client
import io
import json
import re
import ssl
from datetime import datetime, timezone
from types import SimpleNamespace

TIMEOUT = 6
_MAX_RESPONSE = 16384
_active = asyncio.Lock()


def origin(value: str) -> str | None:
    """Return a printable DNS origin. Never accept a path, user info or alternate port."""
    match = re.fullmatch(r"https://([a-zA-Z0-9.-]{1,253})(?::443)?/?", value)
    if not match:
        return None
    host = match[1].lower()
    labels = host.split(".")
    if len(labels) < 2 or not re.fullmatch("[a-z]{2,63}", labels[-1]):
        return None
    if any(not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels):
        return None
    return "https://" + host


def _healthy(raw: bytes, version: str | None) -> bool:
    # Parse the bounded, in-memory reply. HTTPResponse also handles chunked bodies.
    source = SimpleNamespace(makefile=lambda mode: io.BytesIO(raw))
    with http.client.HTTPResponse(source) as response:
        response.begin()
        if response.status != 200:
            return False
        body = json.loads(response.read())
    return (
        isinstance(body, dict)
        and body.get("status") == "ok"
        and isinstance(body.get("version"), str)
        and bool(body["version"])
        and (version is None or body["version"] == version)
    )


async def _check(host: str, version: str | None) -> tuple[str, str | None]:
    reader, writer = await asyncio.open_connection(
        host, 443, ssl=ssl.create_default_context(), server_hostname=host
    )
    try:
        expiry = ssl.cert_time_to_seconds(writer.get_extra_info("peercert")["notAfter"])
        expires = datetime.fromtimestamp(expiry, timezone.utc).isoformat()
        writer.write(
            f"GET /api/health HTTP/1.0\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode("ascii")
        )
        await writer.drain()
        raw = bytearray()
        while block := await reader.read(4096):
            if len(raw) + len(block) > _MAX_RESPONSE:
                return "unexpected", expires
            raw.extend(block)
        return ("ready" if _healthy(bytes(raw), version) else "unexpected"), expires
    finally:
        writer.close()


async def test_url(value: str, version: str | None = None) -> dict[str, str | None]:
    """Use only the installation's saved address. No proxy, redirects, retries or credentials."""
    url = origin(value)
    result = {"url": url, "status": "unconfigured", "expires": None}
    if not url:
        return result
    if _active.locked():
        result["status"] = "busy"
        return result
    async with _active:
        try:
            result["status"], result["expires"] = await asyncio.wait_for(
                _check(url.removeprefix("https://"), version), TIMEOUT
            )
        except asyncio.TimeoutError:
            result["status"] = "timeout"
        except ssl.SSLCertVerificationError:
            result["status"] = "certificate"
        except OSError:
            result["status"] = "unreachable"
        except (ValueError, OverflowError, RecursionError, KeyError, http.client.HTTPException):
            result["status"] = "unexpected"
    return result
