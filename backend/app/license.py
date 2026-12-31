"""Offline license key verification.

TOD verifies the signature locally. Monitoring continues if coverage lapses.
Adding or reactivating a Client IT account requires an active MSP term.

Key format::

    TOD1-<base64url(payload_json)>.<base64url(signature)>

The payload is compact JSON so a key stays short enough to paste from an
email in one piece.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import date

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

RELEASE_DATE = date.fromisoformat("2027-01-01")
COMMUNITY_LIMIT = 250
ORG_LIMITS = {
    "commercial": 0,
    "legacy_lifetime": 0,
    "msp_starter": 10,
    "msp_pro": 50,
    "msp_unlimited": None,
}


def msp_quote(customers: int) -> tuple[str, int | None, int]:
    """Lowest annual USD price. Prefer the larger allowance at equal prices."""
    if customers < 0:
        raise ValueError("Customer count cannot be negative.")
    if customers < 30:
        return "msp_starter", max(10, customers), 499 + 50 * max(0, customers - 10)
    if customers < 80:
        return "msp_pro", max(50, customers), 1499 + 50 * max(0, customers - 50)
    return "msp_unlimited", None, 2999


def valid_limit(tier: str, limit: int | None) -> bool:
    if limit is None:
        return tier == "msp_unlimited"
    if type(limit) is not int or limit < 0:
        return False
    return (tier, limit) == msp_quote(limit)[:2] or limit == ORG_LIMITS[tier]


KEY_PREFIX = "TOD1-"

# Maximum accepted key length. A well-formed key is ~250 chars; this only
# exists so a pasted novel is rejected before any parsing work happens.
MAX_KEY_CHARS = 4096


class LicenseError(ValueError):
    """Raised when a license key is malformed, unsigned, or altered."""


@dataclass(frozen=True)
class LicenseInfo:
    """The verified contents of a license key.

    ``devices`` is None for an unlimited license, which is the normal shape of
    a key sold at the flat commercial price. A number is only used for keys
    deliberately capped below unlimited.
    """

    licensee: str
    devices: int | None
    issued: str
    license_id: str
    tier: str = "legacy_lifetime"
    updates_until: date | None = None
    max_customer_orgs: int | None = 0

    @property
    def is_unlimited(self) -> bool:
        return self.devices is None


def _b64url_decode(segment: str) -> bytes:
    """Decode unpadded base64url, rejecting anything that is not valid."""
    padding = "=" * (-len(segment) % 4)
    try:
        raw = base64.urlsafe_b64decode(segment + padding)
        if _b64url_encode(raw) != segment:
            raise ValueError
        return raw
    except (binascii.Error, ValueError) as exc:
        raise LicenseError("License key is not valid base64.") from exc


def _b64url_encode(raw: bytes) -> str:
    """Encode to unpadded base64url."""
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def build_payload(
    licensee: str, devices: int | None, issued: str, license_id: str, **claims
) -> bytes:
    """Serialize a payload deterministically.

    Signing and verification must agree byte for byte, so key order and
    separators are pinned here rather than left to json defaults.
    """
    return json.dumps(
        {
            "licensee": licensee,
            "devices": devices,
            "issued": issued,
            "id": license_id,
            **claims,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode()


def format_key(payload: bytes, signature: bytes) -> str:
    """Assemble a pasteable key from a payload and its signature."""
    return f"{KEY_PREFIX}{_b64url_encode(payload)}.{_b64url_encode(signature)}"


def verify_license_key(key: str, public_key_hex: str) -> LicenseInfo:
    """Verify a license key and return its contents.

    Raises LicenseError for anything that is not a genuine, unaltered key
    signed by the holder of the matching private key.
    """
    if not public_key_hex:
        raise LicenseError("No license public key is configured.")

    key = (key or "").strip()
    if not key:
        raise LicenseError("License key is empty.")
    if len(key) > MAX_KEY_CHARS:
        raise LicenseError("License key is too long.")
    if not key.startswith(KEY_PREFIX):
        raise LicenseError("License key does not look like a TOD key.")

    body = key[len(KEY_PREFIX) :]
    if body.count(".") != 1:
        raise LicenseError("License key is malformed.")

    payload_b64, signature_b64 = body.split(".")
    if not payload_b64 or not signature_b64:
        raise LicenseError("License key is malformed.")

    payload = _b64url_decode(payload_b64)
    signature = _b64url_decode(signature_b64)

    try:
        public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
    except (ValueError, binascii.Error) as exc:
        raise LicenseError("Configured license public key is invalid.") from exc

    try:
        public_key.verify(signature, payload)
    except InvalidSignature as exc:
        raise LicenseError("License key signature is not valid.") from exc

    try:
        data = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise LicenseError("License key payload is not valid JSON.") from exc

    if not isinstance(data, dict):
        raise LicenseError("License key payload is not an object.")

    licensee = data.get("licensee")
    devices = data.get("devices")
    issued = data.get("issued")
    license_id = data.get("id")

    if not isinstance(licensee, str) or not licensee.strip():
        raise LicenseError("License key is missing a licensee.")
    # devices must be present and explicit: null means unlimited, a number
    # means a cap. A missing field is a malformed key, not an implied default.
    # bool is a subclass of int; a payload of {"devices": true} must not pass.
    if "devices" not in data:
        raise LicenseError("License key has an invalid device count.")
    if devices is not None and (
        not isinstance(devices, int) or isinstance(devices, bool) or devices < 1
    ):
        raise LicenseError("License key has an invalid device count.")
    if not isinstance(issued, str) or not issued:
        raise LicenseError("License key is missing an issue date.")
    if not isinstance(license_id, str) or not license_id.strip():
        raise LicenseError("License key is missing an id.")

    base = {"licensee", "devices", "issued", "id"}
    if data.keys() == base:
        return LicenseInfo(licensee.strip(), devices, issued, license_id)

    if data.keys() != base | {"tier", "updates_until", "max_customer_orgs"}:
        raise LicenseError("Incomplete or unknown license fields.")
    tier = data["tier"]
    if not isinstance(tier, str) or tier not in ORG_LIMITS or devices is not None:
        raise LicenseError("Invalid license tier or device limit.")
    limit = data["max_customer_orgs"]
    if not valid_limit(tier, limit):
        raise LicenseError("Invalid customer organization limit.")
    start = _date(issued)
    end = _date(data["updates_until"]) if data["updates_until"] is not None else None
    if (end is None) != (tier == "legacy_lifetime") or (end and end < start):
        raise LicenseError("Invalid update period.")
    return LicenseInfo(licensee.strip(), devices, issued, license_id, tier, end, limit)


def _date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (TypeError, ValueError) as exc:
        raise LicenseError("Expected a YYYY-MM-DD license date.") from exc


def license_status(info: LicenseInfo | None, devices: int, customers: int, today: date) -> dict:
    """Advisory only. Perpetual use depends on build date, annual MSP terms also on UTC today."""
    limit = info.devices if info else COMMUNITY_LIMIT
    org_limit = info.max_customer_orgs if info else 0
    end = info.updates_until if info else None
    return {
        "licensed_devices": limit,
        "actual_devices": devices,
        "over_limit": limit is not None and devices > limit,
        "unlimited": limit is None,
        "tier": info.tier if info else "free",
        "licensee": info.licensee if info else None,
        "release_date": RELEASE_DATE,
        "updates_until": end,
        "updates_expired": end is not None and end < RELEASE_DATE,
        "term_expired": bool(info and info.tier.startswith("msp_") and end and end < today),
        "customer_orgs": customers,
        "msp_annual_usd": msp_quote(customers)[2] if customers else None,
        "max_customer_orgs": org_limit,
        "over_org_limit": org_limit is not None and customers > org_limit,
    }
