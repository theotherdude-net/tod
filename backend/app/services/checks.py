"""Service checks: what one may be, and how many an organization and an agent may hold."""

import re
from datetime import timedelta
from ipaddress import ip_address, ip_network
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from app.services.device import require_allowed_address

PER_TENANT, PER_AGENT = 200, 100
Kind = Literal["ping", "traceroute", "dns", "http", "tcp", "certificate"]
# What the server's own runner can do. A traceroute needs a raw socket, which it does not open.
SERVER_KINDS = ["ping", "dns", "http", "tcp", "certificate"]
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
COLUMNS = """id,name,kind,target,port,options,interval_s,timeout_s,from_server,agents,
    failing_after,min_vantages,device_id,enabled,created_at,updated_at"""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dns(Strict):
    server: str = Field(max_length=45)
    record: Literal["A", "AAAA", "CNAME", "MX", "NS", "TXT", "SOA", "PTR"] = "A"


class Http(Strict):
    method: Literal["GET", "HEAD"] = "GET"
    status: int | None = Field(default=None, ge=100, le=599)
    match: str | None = Field(default=None, min_length=1, max_length=200)


class Certificate(Strict):
    warn_days: int = Field(default=14, ge=1, le=90)


OPTIONS = dict(dns=Dns, http=Http, certificate=Certificate)


class Check(Strict):
    name: str = Field(min_length=1, max_length=100)
    kind: Kind
    target: str = Field(min_length=1, max_length=2048)
    port: int | None = Field(default=None, ge=1, le=65535)
    options: dict = {}
    interval_s: int = Field(default=60, ge=30, le=3600)
    timeout_s: int = Field(default=5, ge=1, le=10)
    from_server: bool = True
    agents: list[UUID] = Field(default=[], max_length=20)
    failing_after: int = Field(default=2, ge=1, le=10)
    min_vantages: int = Field(default=1, ge=1)
    device_id: UUID | None = None
    enabled: bool = True


def _refuse(message):
    raise HTTPException(422, message)


# Forms that carry an IPv4 address inside an IPv6 one: compatible, NAT64, 6to4.
_EMBEDS = (ip_network("::/96"), ip_network("64:ff9b::/96"), ip_network("64:ff9b:1::/48"))
_NEVER = tuple(
    ip_network(n)
    for n in (
        "0.0.0.0/8",
        "255.255.255.255/32",
        # Cloud metadata services outside the link-local range.
        "fd00:ec2::254/128",
        "100.100.100.200/32",
        "192.0.0.192/32",
        "168.63.129.16/32",
        "2001::/32",
    )
)


def _never(ip):
    """Addresses that are never a place to check, whatever the device rules allow."""
    inner = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
    if inner is None and ip.version == 6 and any(ip in n for n in _EMBEDS):
        inner = ip_address(int(ip) & 0xFFFFFFFF)
    # ISATAP carries an IPv4 address after 5efe in the last 64 bits.
    if inner is not None or (
        ip.version == 6 and (int(ip) >> 32) & 0xFFFFFFFF in (0x5EFE, 0x2005EFE)
    ):
        return True  # Enter the IPv4 address itself.
    return (
        ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
        or any(ip in n for n in _NEVER if n.version == ip.version)
    )


async def _host(db, tenant, host):
    """A literal address TOD may reach, or a full DNS name. Returns it in one spelling.

    This is a courtesy to the person typing, not the protection. A name can resolve to
    anything later, and inside the service network even a two-label name can be one of TOD's
    own containers. The runner refuses every disallowed address when it connects.
    """
    if "%" in host or any(c <= " " or c == "\x7f" for c in host):
        _refuse("Enter an IP address or a full DNS name such as router.example.net.")
    try:
        literal = ip_address(host.strip("[]"))
    except ValueError:
        name = host.lower().removesuffix(".")
        labels = name.split(".")
        # One label resolves inside the service network, where TOD's own services answer.
        if len(labels) < 2 or len(name) > 253 or not all(_LABEL.match(part) for part in labels):
            _refuse("Enter an IP address or a full DNS name such as router.example.net.")
        if labels[-1] in ("localhost", "localdomain"):
            _refuse("That name points at TOD itself.")
        # A resolver reads 127.1, 0x7f.1 and 127.0.0.1. as addresses although the parser does not.
        if labels[-1].isdigit() or labels[-1].startswith("0x"):
            _refuse("Enter an IP address or a full DNS name such as router.example.net.")
        return name
    if _never(literal):
        _refuse("TOD cannot check that address.")
    await require_allowed_address(db, tenant, str(literal))
    return str(literal)


async def normalize(db, tenant, check: Check) -> dict:
    """Refuse what the runner must never be asked to do. The runner checks again at connect time."""
    row = check.model_dump()
    kind = check.kind
    places = len(set(check.agents)) + check.from_server
    if not places:
        _refuse("Choose at least one place to run the check from.")
    # A remote poller is not held to the kinds it last reported: those change as it is upgraded.
    if check.from_server and kind not in SERVER_KINDS:
        _refuse(
            f"The TOD server and the supplied remote poller cannot run {kind} checks. "
            "Choose a different check type."
        )
    if len(set(check.agents)) != len(check.agents) or check.min_vantages > places:
        _refuse("Minimum locations cannot exceed the places that run the check.")
    try:
        model = OPTIONS.get(kind, Strict)
        row["options"] = model(**check.options).model_dump(exclude_none=True)
    except ValidationError:
        _refuse(f"Those options do not apply to a {kind} check.")
    if kind == "http":
        bad = "Enter a URL that starts with http:// or https://."
        if any(c <= " " or c == "\x7f" for c in check.target):
            _refuse(bad)
        try:
            url = urlsplit(check.target)
            port = url.port
        except ValueError:
            _refuse(bad)
        if url.scheme not in ("http", "https") or not url.hostname or port == 0 or url.fragment:
            _refuse(bad)
        if "@" in url.netloc or "\\" in check.target:
            _refuse("A check cannot carry a user name or password.")
        if check.port is not None:
            _refuse("Put the port in the URL.")
        host = await _host(db, tenant, url.hostname)
        host = f"[{host}]" if ":" in host else host
        # Stored in one spelling, so the runner and the reader see the same target.
        row["target"] = urlunsplit(
            (url.scheme, host + (f":{port}" if port else ""), url.path or "/", url.query, "")
        )
    else:
        row["target"] = await _host(db, tenant, check.target)
        if kind == "tcp" and check.port is None:
            _refuse("A TCP check needs a port.")
        if kind == "certificate":
            row["port"] = check.port or 443
        elif kind != "tcp" and check.port is not None:
            _refuse(f"A {kind} check has no port.")
    if kind == "dns":
        try:
            ip_address(check.options["server"])
        except ValueError:
            _refuse("Enter the DNS server as an IP address.")
        row["options"]["server"] = await _host(db, tenant, check.options["server"])
    return row


async def within_limits(db, tenant, row, existing=None):
    """Hold the counts for this transaction, then compare them."""
    p = dict(t=tenant, id=existing, agents=row["agents"])
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), dict(key=f"checks:{tenant}")
    )
    total = await db.scalar(
        text("""SELECT count(*) FROM checks
            WHERE tenant_id=:t AND id IS DISTINCT FROM CAST(:id AS uuid)"""),
        p,
    )
    if total >= PER_TENANT:
        raise HTTPException(409, f"An organization can have {PER_TENANT} checks.")
    if row["agents"]:
        busiest = await db.scalar(
            text("""SELECT max(n) FROM (SELECT count(*) AS n FROM checks c, unnest(c.agents) a
                WHERE c.tenant_id=:t AND c.id IS DISTINCT FROM CAST(:id AS uuid)
                  AND a=ANY(CAST(:agents AS uuid[])) GROUP BY a) used"""),
            p,
        )
        if (busiest or 0) >= PER_AGENT:
            raise HTTPException(409, f"A remote poller can run {PER_AGENT} checks.")


def verdict(check, results, now) -> dict:
    """What several places say about one target.

    A place that sent nothing recent, or could not run the check, is silent. It says nothing
    about the target, so it never helps make a failure. A place is failing only after
    failing_after failures in a row. Fewer failing places than min_vantages is "partial".
    """
    places = ["server"] * bool(check["from_server"]) + list(check["agents"])
    fresh = timedelta(seconds=3 * check["interval_s"])
    by_place = {place: [] for place in places}
    for r in results:
        place = "server" if r["vantage_id"] is None else r["vantage_id"]
        if place in by_place:
            by_place[place].append(r)
    failing, passing, silent, shown = [], [], [], {}
    for place, rows in by_place.items():
        rows.sort(key=lambda r: r["at"], reverse=True)
        latest = rows[0] if rows else None
        failures = next((n for n, r in enumerate(rows) if r["state"] != "fail"), len(rows))
        shown[place] = dict(
            state=latest and latest["state"],
            at=latest and latest["at"],
            failures=failures,
            latency_ms=latest and latest.get("latency_ms"),
            since=None,
        )
        if (
            not latest
            or not now - fresh <= latest["at"] <= now
            or latest["state"] in ("error", "unsupported")
        ):
            silent.append(place)
        elif failures >= check["failing_after"]:
            failing.append(place)
            shown[place]["since"] = rows[failures - 1]["at"]
        else:
            passing.append(place)
    if len(failing) >= check["min_vantages"]:
        state = "failing"
    elif failing:
        state = "partial"
    elif passing:
        state = "passing"
    else:
        state = "unknown"
    since = min((shown[place]["since"] for place in failing), default=None)
    return dict(
        state=state,
        since=since,
        failing=failing,
        passing=passing,
        silent=silent,
        by_vantage=shown,
    )
