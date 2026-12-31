"""Read-only operator checks. Only allowlisted aggregate fields leave the service."""

import asyncio
import functools
import io
import json
import logging
import shutil
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import text

from app.config import settings
from app.database import AdminAsyncSessionLocal
from app.observability import _check_nats, _check_postgres, _check_redis
from app.services.email_service import SMTPConfig, send_email
from app.services.email_templates import render_email
from app.services.queue_health import stored_readings

logger = logging.getLogger(__name__)
GIB = 1024**3


def setup_notices() -> list[str]:
    """Say when the server does not limit accounts to setup, and which origin is why.

    It limits them only where every configured origin is HTTPS.
    """
    plain = settings.plain_http_origins()
    if not plain:
        return []
    return [
        "Account security setup is unavailable without HTTPS, and this install has a "
        f"configured address that is not HTTPS ({', '.join(plain)}). Accounts that "
        "have not completed setup are protected by password only."
    ]


async def _http_probe(url):
    async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
        response = await client.get(url)
        return {"status": "up" if response.status_code == 200 else "down"}


async def _timed(name, request):
    started = time.monotonic()
    try:
        result = await asyncio.wait_for(request, timeout=6)
        up = result["status"] == "up"
    except Exception:
        up = False
    return {
        "name": name,
        "ok": up,
        "detail": "Reachable" if up else "Unavailable",
        "latency_ms": round((time.monotonic() - started) * 1000, 1),
    }


async def dependencies():
    probes = {
        "PostgreSQL": _check_postgres(),
        "Redis": _check_redis(settings.REDIS_URL),
        "NATS": _check_nats(settings.NATS_URL),
        "OpenBao": _http_probe(settings.OPENBAO_ADDR.rstrip("/") + "/v1/sys/health?standbyok=true"),
    }
    if settings.PROMETHEUS_URL:
        probes["Prometheus"] = _http_probe(settings.PROMETHEUS_URL.rstrip("/") + "/-/ready")
    return list(await asyncio.gather(*(_timed(k, v) for k, v in probes.items())))


async def database_summary():
    async with AdminAsyncSessionLocal() as session:
        result = await session.execute(
            text("""
        SELECT current_setting('server_version_num')::int / 10000 AS major,
         (SELECT extversion FROM pg_extension WHERE extname='timescaledb') AS timescale,
         (SELECT version_num FROM alembic_version LIMIT 1) AS revision,
         (SELECT extract(epoch FROM now()-max(last_seen_at))::int FROM poller_heartbeats) AS age,
         pg_database_size(current_database()) AS db_bytes,
         count(*) AS routers,
         count(*) FILTER (WHERE b.created_at >= now()-interval '48 hours' AND b.encryption_tier=2
                 AND (b.commit_sha IS DISTINCT FROM d.verified_backup_sha OR d.backup_verified_at IS NOT NULL)
                 AND (d.backup_failed_at IS NULL OR d.backup_failed_at < b.created_at)) AS protected,
         count(*) FILTER (WHERE b.commit_sha=d.verified_backup_sha AND d.backup_verified_at IS NOT NULL) AS verified
        FROM devices d LEFT JOIN LATERAL (
          SELECT created_at,encryption_tier,commit_sha FROM config_backup_runs
          WHERE device_id=d.id AND tenant_id=d.tenant_id ORDER BY created_at DESC LIMIT 1
        ) b ON true WHERE d.device_type='routeros'
        """)
        )
        return result.mappings().one()


def storage():
    try:
        usage = shutil.disk_usage(settings.GIT_STORE_PATH)
        return {
            "name": "Backup storage",
            "ok": usage.free >= 2 * GIB and usage.free >= usage.total * 0.1,
            "detail": f"{usage.free / GIB:.1f} GiB free of {usage.total / GIB:.1f} GiB",
        }
    except OSError:
        return {"name": "Backup storage", "ok": False, "detail": "Backup path unavailable"}


_INSIDE = text("""SELECT count(*) FROM devices WHERE CASE WHEN pg_input_is_valid(ip_address,'inet')
    THEN CAST(ip_address AS inet) <<= ANY(CAST(CAST(:networks AS text[]) AS cidr[])) END""")


async def reserved_networks():
    """Devices recorded inside a network the operator reserved, for every organization.

    Reserving a network refuses new and changed addresses. A device recorded before
    that keeps its address and is still polled, so the operator is told how many there are.
    """
    from fastapi import HTTPException

    from app.services.device import _denied_device_networks

    name = "Reserved networks"
    try:
        networks = [str(n) for n in _denied_device_networks()]
    except HTTPException:
        detail = (
            "The list of reserved networks is not valid. Every new and changed address is refused."
        )
        return {"name": name, "ok": False, "detail": detail}
    if not networks:
        return None
    try:
        async with AdminAsyncSessionLocal() as session:
            count = await asyncio.wait_for(session.scalar(_INSIDE, dict(networks=networks)), 6)
    except Exception:
        return {"name": name, "ok": False, "detail": "Could not count devices in reserved networks"}
    if not count:
        return {"name": name, "ok": True, "detail": "No device is inside a reserved network"}
    some = "1 device has" if count == 1 else f"{count} devices have"
    return {
        "name": name,
        "ok": False,
        "detail": f"{some} an address inside a reserved network. They are still polled. "
        "New and changed addresses there are refused.",
    }


_ANOTHERS = text("""SELECT count(DISTINCT d.id) FROM devices d
    JOIN unnest(CAST(:owners AS text[]), CAST(CAST(:networks AS text[]) AS cidr[])) AS a(owner, network)
      ON CAST(d.tenant_id AS text) <> a.owner
    WHERE CASE WHEN pg_input_is_valid(d.ip_address,'inet')
        THEN CAST(d.ip_address AS inet) <<= a.network END""")


def _unowned(owners):
    """Keys of the site table that are not an organization id as TOD writes one, in words."""
    import uuid

    def is_id(key):
        try:
            return str(uuid.UUID(key)) == key
        except ValueError:
            return False

    odd = sorted({o for o in owners if not is_id(o)})
    if not odd:
        return ""
    named = [f'"{key[:40]}…"' if len(key) > 40 else f'"{key}"' for key in odd[:3]]
    rest = f"{len(odd) - 3} more" if len(odd) > 3 else named.pop() if len(named) > 1 else ""
    listed = ", ".join(named) + (f" and {rest}" if rest else "")
    if len(odd) == 1:
        return (
            f"{listed} in TOD_VPN_SITE_ROUTES matches no organization, so its networks are "
            "refused for every organization. An organization id is written in lower case."
        )
    return (
        f"{listed} in TOD_VPN_SITE_ROUTES match no organization, so their networks are "
        "refused for every organization. An organization id is written in lower case."
    )


async def site_networks_line():
    """Devices recorded inside a site network allotted to another organization.

    Such an address is refused when it is saved. A device recorded before the network was
    allotted keeps its address and is still polled, so the operator is told how many there
    are. A key that is no organization's id allots its networks to nobody; it is named,
    because it is most often an id mistyped.
    """
    from app.services.vpn_service import site_networks

    name = "Site networks"
    try:
        table = site_networks()
    except ValueError:
        detail = (
            "TOD_VPN_SITE_ROUTES cannot be read. Until it is corrected, no service check "
            "runs from the server and private addresses are refused for every organization."
        )
        return {"name": name, "ok": False, "detail": detail}
    if not table:
        return None
    asked = dict(owners=[o for o, _ in table], networks=[str(n) for _, n in table])
    unowned = _unowned(asked["owners"])
    try:
        async with AdminAsyncSessionLocal() as session:
            count = await asyncio.wait_for(session.scalar(_ANOTHERS, asked), 6)
    except Exception:
        detail = "Could not count devices in other organizations' site networks"
        return {"name": name, "ok": False, "detail": detail}
    if not count:
        detail = unowned or "No device is inside another organization's site network"
        return {"name": name, "ok": not unowned, "detail": detail}
    some = "1 device has" if count == 1 else f"{count} devices have"
    detail = (
        f"{some} an address inside a site network allotted to another organization. "
        "They are still polled. New and changed addresses there are refused."
    )
    return {"name": name, "ok": False, "detail": f"{detail} {unowned}".strip()}


@functools.cache
def _migrations():
    # The image carries the migrations beside the application, as the migration job needs them.
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[2]
    config = Config(root / "alembic.ini")
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def shipped_revision():
    """The newest schema revision among the migrations this release carries."""
    try:
        return _migrations().get_current_head()
    except Exception:
        return None


def schema_difference(database):
    """Why the database's schema is not this release's, in words. None when they match."""
    expected = shipped_revision()
    if expected is None:
        return "this release's migrations could not be read, so the schema cannot be compared"
    if database == expected:
        return None
    if not database:
        return f"Database has no recorded schema, this release expects {expected}: run the migration job"
    said = f"Database at {database}, this release expects {expected}"
    try:
        known = _migrations().get_revision(database) is not None
    except Exception:
        known = False
    if known:
        return said + ": run the migration job"
    return said + ": run the release that matches the database"


# A hypertable's rows are stored in chunk tables that carry no row-security policy. The
# application's grants are made by column, which this TimescaleDB version does not hand to
# chunks. This asks the catalog whether that still holds: a chunk granted, as a table or by
# column, to PUBLIC or to a role that neither owns it nor is exempt from row security.
_OPEN_CHUNKS = text("""SELECT count(*) FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
    WHERE i.inhparent IN (SELECT format('%I.%I', hypertable_schema, hypertable_name)::regclass
                          FROM timescaledb_information.hypertables)
      AND (EXISTS (SELECT FROM aclexplode(c.relacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
                   WHERE a.grantee <> c.relowner
                     AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls)))
           OR EXISTS (SELECT FROM pg_attribute t CROSS JOIN LATERAL aclexplode(t.attacl) a
                      LEFT JOIN pg_roles r ON r.oid = a.grantee
                      WHERE t.attrelid = c.oid AND a.grantee <> c.relowner
                        AND (a.grantee = 0 OR NOT (r.rolsuper OR r.rolbypassrls))))""")


async def stored_data_isolation():
    """Whether any chunk table can be reached without the organization check."""
    name = "Stored data isolation"
    try:
        async with AdminAsyncSessionLocal() as session:
            count = await asyncio.wait_for(session.scalar(_OPEN_CHUNKS), 6)
    except Exception:
        return {"name": name, "ok": False, "detail": "Could not check grants on stored data"}
    if not count:
        return {
            "name": name,
            "ok": True,
            "detail": "No stored-data table is open to organization sessions",
        }
    some = "1 stored-data table is" if count == 1 else f"{count} stored-data tables are"
    return {
        "name": name,
        "ok": False,
        "detail": f"{some} granted to a role that row security applies to, which lets an "
        "organization session read other organizations' stored data. Revoke that grant from the "
        "table and from its chunk tables.",
    }


async def report():
    checks = await dependencies()
    checks.append(await asyncio.to_thread(storage))
    checks.append(await stored_data_isolation())
    checks.append(await stored_readings())
    for line in (await reserved_networks(), await site_networks_line()):
        if line:
            checks.append(line)
    try:
        row = await asyncio.wait_for(database_summary(), timeout=6)
        age = row["age"]
        behind = await asyncio.to_thread(schema_difference, row["revision"])
        checks.extend(
            [
                {
                    "name": "Poller heartbeat",
                    "ok": age is not None and 0 <= age <= 180,
                    "detail": f"{age}s ago" if age is not None else "No heartbeat",
                },
                {
                    "name": "Database compatibility",
                    "ok": row["major"] == 17 and row["timescale"] == "2.32.3" and not behind,
                    "detail": f"PostgreSQL {row['major']} · TimescaleDB {row['timescale']} · schema {row['revision']} · {row['db_bytes'] / GIB:.2f} GiB"
                    + (f" · {behind}" if behind else ""),
                },
                {
                    "name": "Router backups",
                    "ok": row["routers"] == row["protected"],
                    "detail": f"{row['protected']} of {row['routers']} protected within 48h · {row['verified']} latest revisions verified",
                },
            ]
        )
    except Exception:
        checks.append(
            {
                "name": "Database inspection",
                "ok": False,
                "detail": "Could not check schema, heartbeat or backups",
            }
        )
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "version": settings.APP_VERSION,
        "email_enabled": bool(settings.SYSTEM_ALERT_EMAIL),
        "notices": setup_notices(),
        "checks": checks,
        "passed": all(c["ok"] for c in checks),
    }


def bundle(snapshot):
    # Never archive arbitrary exception text, raw metrics, logs, hostnames or settings.
    safe = {k: snapshot[k] for k in ("checked_at", "version", "passed")}
    safe["checks"] = [
        {k: c[k] for k in ("name", "ok", "detail", "latency_ms") if k in c}
        for c in snapshot["checks"]
    ]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("system-checks.json", json.dumps(safe, indent=2))
        archive.writestr(
            "README.txt",
            "Point-in-time TOD system checks. Review before sharing. No router configuration, logs or credentials are included. This file is not a backup.\n",
        )
    return out.getvalue()


class HealthMonitor:
    """Notify only after a persistent failure and once on recovery."""

    def __init__(self):
        self.previous = set()
        self.reported = set()

    async def observe(self, snapshot):
        failing = {c["name"] for c in snapshot["checks"] if not c["ok"]}
        tested = {c["name"] for c in snapshot["checks"]}
        if "Database compatibility" in tested:
            tested.add("Database inspection")
        opened = (self.previous & failing) - self.reported
        recovered = (self.reported & tested) - failing
        self.previous = failing
        if not opened and not recovered:
            return
        title = "TOD system health · " + ("Attention needed" if opened else "Recovery")
        rows = tuple(
            (k, ", ".join(sorted(v)))
            for k, v in (
                ("Failing", opened),
                ("Recovered", recovered),
                ("Still failing", self.reported & failing),
            )
            if v
        )
        html = render_email(
            title,
            "The Other Dude · System Health",
            rows=rows,
            tone="critical" if opened else "resolved",
        )
        await send_email(
            settings.SYSTEM_ALERT_EMAIL,
            title,
            html,
            "\n".join(f"{name} · {value}" for name, value in rows),
            SMTPConfig(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                settings.SMTP_USER,
                settings.SMTP_PASSWORD,
                settings.SMTP_USE_TLS,
                settings.SMTP_FROM_ADDRESS,
            ),
        )
        self.reported = (self.reported - recovered) | opened


async def monitor():
    watcher = HealthMonitor()
    while True:
        try:
            await watcher.observe(await report())
        except Exception:
            logger.warning("System health notification check failed")
        await asyncio.sleep(60)
