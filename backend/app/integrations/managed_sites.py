"""Operator-managed UniFi bindings. File bindings take precedence."""

import asyncio
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text

from app.config import settings
from app.database import AdminAsyncSessionLocal
from .unifi import Binding, bindings


async def configured(tenant_id: UUID | None):
    files = await asyncio.to_thread(bindings, settings.TOD_INTEGRATIONS_FILE, None)
    occupied = {(b.console_id or b.origin.host, b.site_id) for b in files}
    result = [b for b in files if tenant_id is None or b.tenant_id == tenant_id]
    query = "SELECT id, tenant_id, console_id, site_id, label, encrypted_key, local_ip, tls_name, ca_pem FROM unifi_sites"
    if tenant_id is not None:
        query += " WHERE tenant_id=:tenant"
    async with AdminAsyncSessionLocal.begin() as db:
        rows = (await db.execute(text(query), {"tenant": tenant_id})).mappings().all()
        links = {}
        if rows:
            pairs = await db.execute(
                text("""SELECT unifi_site_id, unifi_source_id, id
                FROM devices WHERE unifi_site_id = ANY(CAST(:ids AS uuid[]))
                AND device_type='snmp'"""),
                {"ids": [r["id"] for r in rows]},
            )
            for site, source, device in pairs:
                links.setdefault(site, {})[source] = device
    for row in rows:
        if (row["console_id"] or str(row["local_ip"]), row["site_id"]) in occupied:
            continue
        entry = Binding(
            origin=f"https://{row['local_ip']}" if row["local_ip"] else "https://api.ui.com",
            key_file="/dev/null",
            monitor=True,
            project_status=True,
            snmp_links=links.get(row["id"], {}),
            **{k: row[k] for k in ("id", "tenant_id", "console_id", "site_id", "label")},
        )
        entry._pem = row["ca_pem"]
        entry._tls_name = row["tls_name"]
        entry._encrypted_key = SecretStr(row["encrypted_key"])
        result.append(entry)
    return result
