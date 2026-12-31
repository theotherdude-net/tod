"""One durable claim per device. Never retry an unconfirmed write."""

import asyncio
import json
import hashlib
import logging
from collections import defaultdict

from sqlalchemy import text
from fastapi import HTTPException

from app.database import AdminAsyncSessionLocal
from app.services import routeros_proxy as proxy
from app.services.audit_service import log_action
from app.services.crypto import encrypt_data_transit, decrypt_data_transit
from app.security.command_blocklist import check_command_safety, check_path_safety

FIELDS = {
    "/ip/dns": "servers allow-remote-requests",
    "/ip/firewall/filter": "chain action src-address dst-address protocol dst-port comment",
    "/ip/address": "address interface comment",
    "/interface/vlan": "name vlan-id interface",
    "/queue/simple": "name target max-limit comment",
    "/ip/dns/static": "name address type comment",
}


def validate(plan):
    if plan.get("command"):
        check_command_safety(plan["command"])
    else:
        path = plan["path"]
        check_path_safety(path, write=True)
        if path not in FIELDS or not set(plan["properties"]) <= set(FIELDS[path].split()):
            raise HTTPException(422, "Unsupported configuration fields")


def dependencies(rows, targets):
    children = defaultdict(set)
    names = {r.id: r.hostname for r in rows}
    for r in rows:
        for parent in (r.gateway, r.upstream_id):
            if parent in names and parent != r.id:
                children[parent].add(r.id)
    result = []
    for root in targets:
        seen = {root}
        pending = list(children[root])
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                pending.extend(children[node])
        seen.remove(root)
        if seen:
            result.append(
                dict(
                    id=str(root),
                    name=names[root],
                    count=len(seen),
                    fingerprint=hashlib.sha256(
                        ",".join(map(str, sorted(seen))).encode()
                    ).hexdigest(),
                    affected=[
                        dict(
                            id=str(i),
                            name=names[i],
                        )
                        for i in sorted(seen)[:50]
                    ],
                )
            )
    return result


async def inventory(db, tenant, ids):
    rows = (
        await db.execute(
            text("""SELECT d.id,d.hostname,d.device_type,d.status,d.upstream_id,p.device_id gateway
        FROM devices d LEFT JOIN vpn_targets t ON t.device_id=d.id AND t.tenant_id=d.tenant_id
        LEFT JOIN vpn_peers p ON p.id=t.peer_id AND p.tenant_id=d.tenant_id AND p.is_enabled
        WHERE d.tenant_id=:t"""),
            dict(t=tenant),
        )
    ).all()
    by_id = {r.id: r for r in rows}
    if any(i not in by_id or by_id[i].device_type != "routeros" for i in ids):
        raise HTTPException(404, "RouterOS target unavailable")
    return [by_id[i] for i in ids], dependencies(rows, ids)


async def snapshot(device, plan):
    reply = await proxy.browse_menu(device, plan["path"])
    rows = reply.get("data")
    if not reply.get("success") or not isinstance(rows, list):
        raise ValueError("Read unavailable")
    props = plan["properties"]
    if plan["path"] == "/ip/dns":
        if len(rows) != 1:
            raise ValueError("Missing singleton")
        return {k: rows[0].get(k) for k in props}
    return sum(all(row.get(k) == v for k, v in props.items()) for row in rows)


def matches(actual, props):
    return all(
        actual.get(k) == v
        or (k == "allow-remote-requests" and {"true": "yes", "false": "no"}.get(actual.get(k)) == v)
        for k, v in props.items()
    )


async def perform(device, plan, phase, prior):
    validate(plan)
    if plan.get("command"):
        reply = await proxy.execute_cli(device, plan["command"])
        if not reply.get("success"):
            error = reply.get("error")
            return "unknown", {"error": str(error)[:500]} if error else {}
        output = json.dumps(reply.get("data"), ensure_ascii=False)
        if len(output) > 16384:
            output = output[:16384] + "\n[truncated]"
        return "success", {"output": output}
    current = await snapshot(device, plan)
    path, props = plan["path"], plan["properties"]
    singleton = path == "/ip/dns"
    if phase == "preview":
        return "pending", dict(before=current, proposed=props)
    if current != prior["before"]:
        return "drift", dict(prior, observed=current)
    already_present = matches(current, props) if singleton else current > 0
    if already_present:
        return "unchanged", dict(prior, after=current)
    if singleton:
        reply = await proxy.update_entry(device, path, "", props)
    else:
        reply = await proxy.add_entry(device, path, props)
    if not reply.get("success"):
        return "unknown", prior
    after = await snapshot(device, plan)
    verified = matches(after, props) if singleton else after == current + 1
    return "verified" if verified else "unverified", dict(prior, after=after)


async def claim(db):
    run = (
        await db.execute(
            text("""SELECT * FROM bulk_runs
        WHERE state IN ('preview','queued') OR
            (state IN ('reading','running','pausing','stopping') AND updated_at<now()-interval '2 minutes')
        ORDER BY updated_at LIMIT 1 FOR UPDATE SKIP LOCKED""")
        )
    ).first()
    if not run:
        return None
    args = dict(id=run.id, t=run.tenant_id, u=run.user_id)

    async def transition(state):
        await db.execute(
            text("UPDATE bulk_runs SET state=:state,updated_at=now() WHERE id=:id"),
            dict(args, state=state),
        )

    if run.state in ("running", "reading", "pausing", "stopping"):
        await db.execute(
            text("""UPDATE bulk_steps SET state=CASE WHEN state='reading' THEN 'waiting' ELSE 'unknown' END
            WHERE run_id=:id AND state IN ('reading','running')"""),
            args,
        )
        await transition(
            {
                "reading": "preview",
                "running": "paused",
                "pausing": "paused",
                "stopping": "cancelled",
            }[run.state]
        )
        return True
    allowed = await db.scalar(
        text("""SELECT EXISTS(SELECT FROM users WHERE id=:u AND is_active AND
        (role='super_admin' OR (tenant_id=:t AND role IN ('operator','tenant_admin'))))"""),
        args,
    )
    if not allowed or not await db.scalar(
        text("SELECT created_at>now()-interval '24 hours' FROM bulk_runs WHERE id=:id"), args
    ):
        await transition("expired")
        return True
    preview = run.state == "preview"
    step = (
        await db.execute(
            text("""SELECT * FROM bulk_steps WHERE run_id=:id AND state=:wanted
        ORDER BY position LIMIT 1"""),
            dict(args, wanted="waiting" if preview else "pending"),
        )
    ).first()
    if not step:
        await transition("ready" if preview else "finished")
        return True
    # Serialize competing runs even when several API workers claim at once.
    locked = await db.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtextextended(CAST(:device AS text), 0))"),
        dict(device=str(step.device_id)),
    )
    if not locked or await db.scalar(
        text(
            "SELECT EXISTS(SELECT FROM bulk_steps WHERE device_id=:device AND state IN ('running','reading'))"
        ),
        dict(device=step.device_id),
    ):
        await transition(run.state)
        return False
    state = "reading" if preview else "running"
    await db.execute(
        text("UPDATE bulk_steps SET state=:s WHERE run_id=:id AND position=:p"),
        dict(args, s=state, p=step.position),
    )
    await transition(state)
    await log_action(
        db,
        run.tenant_id,
        run.user_id,
        "bulk_" + state,
        resource_type="bulk",
        resource_id=str(run.id),
        device_id=step.device_id,
        transactional=True,
    )
    return run, step


async def execute(run, step):
    tenant = str(run.tenant_id)
    async with AdminAsyncSessionLocal() as db:
        try:
            devices, impact = await inventory(db, run.tenant_id, [step.device_id])
        except HTTPException:
            return "missing", step.evidence
        if impact != [i for i in run.impact if i["id"] == str(step.device_id)]:
            return "impact_changed", step.evidence
        if devices[0].status != "online":
            return "offline", step.evidence
    plan = json.loads(await decrypt_data_transit(run.payload, tenant))
    prior = json.loads(await decrypt_data_transit(step.evidence, tenant)) if step.evidence else {}
    status, data = await perform(str(step.device_id), plan, run.state, prior)
    return status, await encrypt_data_transit(json.dumps(data), tenant)


async def tick():
    async with AdminAsyncSessionLocal.begin() as db:
        work = await claim(db)
    if not isinstance(work, tuple):
        return bool(work)
    run, step = work
    preview = run.state == "preview"
    try:
        async with asyncio.timeout(85):
            status, evidence = await execute(run, step)
    except Exception:
        status, evidence = ("unavailable" if preview else "unknown"), step.evidence
    async with AdminAsyncSessionLocal.begin() as db:
        state = await db.scalar(
            text("SELECT state FROM bulk_runs WHERE id=:id FOR UPDATE"), dict(id=run.id)
        )
        if state not in ("reading", "running", "pausing", "stopping"):
            return True
        updated = await db.execute(
            text("""UPDATE bulk_steps SET state=:s,evidence=:e
            WHERE run_id=:id AND position=:p AND state IN ('reading','running')"""),
            dict(id=run.id, p=step.position, s=status, e=evidence),
        )
        if updated.rowcount:
            next_state = "preview" if preview else "queued"
            if status in ("unknown", "unverified", "drift", "impact_changed", "missing"):
                next_state = "paused" if not preview else "failed"
            if state == "pausing":
                next_state = "paused"
            if state == "stopping":
                next_state = "cancelled"
            await db.execute(
                text("UPDATE bulk_runs SET state=:s,updated_at=now() WHERE id=:id"),
                dict(s=next_state, id=run.id),
            )
            await log_action(
                db,
                run.tenant_id,
                run.user_id,
                "bulk_" + status,
                resource_type="bulk",
                resource_id=str(run.id),
                device_id=step.device_id,
                transactional=True,
            )
    return True


async def worker():
    from app.services.rollout_watch import reconcile

    recovery = 0
    cleanup = 0
    while True:
        try:
            now = asyncio.get_running_loop().time()
            if now >= recovery:
                async with AdminAsyncSessionLocal.begin() as db:
                    await reconcile(db)
                recovery = now + 60
            if now >= cleanup:
                async with AdminAsyncSessionLocal.begin() as db:
                    await db.execute(
                        text(
                            "UPDATE bulk_runs SET state='expired' WHERE state IN ('paused','ready') AND created_at<now()-interval '24 hours'"
                        )
                    )
                    await db.execute(
                        text(
                            "DELETE FROM bulk_runs WHERE created_at<now()-interval '30 days' AND state IN ('expired','finished','cancelled','failed')"
                        )
                    )
                cleanup = now + 3600
            if await tick():
                continue
        except Exception as exc:
            logging.getLogger(__name__).warning("Bulk queue unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(2)
