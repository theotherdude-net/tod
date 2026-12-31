"""Bounded directory, overview and dependency pages from one scoped snapshot."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class Workspace(BaseModel):
    mode: Literal["devices", "network", "overview"]
    term: str = Field("", max_length=255)
    group: str = Field("", max_length=50)
    site: str = Field("", max_length=255)
    issues: bool = False
    status: str = Field("", max_length=32)
    incident: UUID | None = None
    freshness: int = Field(10, ge=2, le=1440)
    focus: UUID | None = None
    page: int | None = Field(None, ge=0)
    children: dict[UUID, int] = Field(default_factory=dict, max_length=6)


def family(d):
    if d["unifi_linked"]:
        return "UniFi"
    return {"routeros": "MikroTik", "proxmox": "Proxmox VE", "snmp": "SNMP"}.get(
        d["device_type"], "Other"
    )


def reporting(d):
    return d["status"] == "online" and not d.get("stale", False)


def problem(d):
    return not d.get("in_maintenance") and not reporting(d)


def order(d):
    parts = re.split(r"([0-9]+)", (d["hostname"] or "").casefold())
    return (
        not problem(d),
        family(d),
        tuple(int(p) if i % 2 else p for i, p in enumerate(parts)),
        str(d["id"]),
    )


def page(rows, size, requested=None, focus=None):
    if requested is None:
        requested = next((i // size for i, d in enumerate(rows) if d["id"] == focus), 0)
    pages = max(1, (len(rows) + size - 1) // size)
    number = max(0, min(requested, pages - 1))
    return dict(
        items=rows[number * size : (number + 1) * size], page=number, pages=pages, total=len(rows)
    )


def workspace(rows, opts):
    cutoff = datetime.now(UTC) - timedelta(minutes=opts.freshness)

    def stale(d):
        if d["status"] != "online" or "last_seen" not in d:
            return False
        seen = d["last_seen"]
        if isinstance(seen, str):
            seen = datetime.fromisoformat(seen)
        return seen is None or seen < cutoff

    rows = sorted((dict(d, stale=stale(d)) for d in rows), key=order)
    by_id = {d["id"]: d for d in rows}
    groups = {}
    sites = set()
    children = defaultdict(list)
    parents = {}
    for d in rows:
        info = groups.setdefault(
            family(d), dict(count=0, issues=0, online=0, maintenance=0, example=d)
        )
        info["count"] += 1
        info["issues"] += problem(d)
        info["online"] += reporting(d)
        info["maintenance"] += bool(d.get("in_maintenance"))
        if d["site_name"]:
            sites.add(d["site_name"])
        parent = by_id.get(d["upstream_id"])
        if parent and parent is not d and parent["tenant_id"] == d["tenant_id"]:
            children[parent["id"]].append(d)
            parents[d["id"]] = parent
    result = dict(
        total=len(rows),
        stale=sum(d["stale"] and not d.get("in_maintenance") for d in rows),
        online=sum(g["online"] for g in groups.values()),
        maintenance=sum(g["maintenance"] for g in groups.values()),
        issues=sum(g["issues"] for g in groups.values()),
        groups=groups,
        sites=sorted(sites) if opts.mode != "overview" else [],
        missing=bool(opts.focus and opts.focus not in by_id),
    )
    term = opts.term.strip().casefold()

    def matches(d):
        if (
            (opts.issues and not problem(d))
            or (opts.status and opts.status != d["status"])
            or (opts.group and opts.group != family(d))
            or (opts.site and opts.site != d["site_name"])
        ):
            return False
        fields = ("hostname", "ip_address", "model", "tenant_name", "site_name", "status")
        return (
            not term or term in " ".join([str(d[k] or "") for k in fields] + [family(d)]).casefold()
        )

    if opts.mode == "overview":
        candidates = [d for d in rows if d["device_type"] != "proxmox"]

        def rank(d):
            return (
                problem(d),
                not (d["unifi_linked"] and d["id"] in children),
                d["id"] not in children,
            )

        if opts.incident and opts.incident not in by_id:
            return dict(result, missing=True, current=None, items=[], candidates=0)
        subject = by_id.get(opts.incident) or next((d for d in rows if problem(d)), None)
        root = parents.get(subject["id"], subject) if subject else None
        preferred = opts.focus or (root and root["id"])
        chosen = next((d for d in candidates if d["id"] == preferred), None) or min(
            candidates, key=rank, default=None
        )
        subject = subject or chosen or next(iter(rows), None)
        if subject:
            root = parents.get(subject["id"], subject)
            result.update(
                current=subject,
                downstream_online=sum(reporting(d) for d in children.get(root["id"], [])),
                downstream_issues=sum(problem(d) for d in children.get(root["id"], [])),
                parent=parents.get(subject["id"]),
                related=page(
                    children.get(root["id"], []), 5, opts.children.get(root["id"]), subject["id"]
                ),
            )
        choices = [d for d in candidates if d is not chosen and matches(d)][:24]
        return dict(
            result, items=([chosen] if chosen else []) + choices, candidates=len(candidates)
        )

    filtered = [d for d in rows if matches(d)]
    result["matches"] = len(filtered)
    if opts.mode == "devices":
        directory = page(filtered, 15, opts.page, opts.focus)
        items = directory["items"]
        current = next((d for d in items if d["id"] == opts.focus), items[0] if items else None)
        uid = current["id"] if current else None
        return dict(
            result,
            directory=directory,
            current=current,
            parent=parents.get(uid),
            related=page(children.get(uid, []), 5, opts.children.get(uid)),
        )

    wanted = {d["id"] for d in filtered}
    visible = {}
    roots = []
    for root in rows:
        uid = root["id"]
        if uid in parents and uid not in children:
            continue
        kids = children.get(uid, [])
        if uid not in wanted:
            kids = [d for d in kids if d["id"] in wanted]
            if not kids:
                continue
        roots.append(root)
        visible[uid] = kids

    def priority(d):
        kids = children.get(d["id"], [])
        return not (problem(d) or any(map(problem, kids))), not kids, family(d)

    roots.sort(key=priority)
    anchor = parents.get(opts.focus, {}).get("id", opts.focus)
    branches = page(roots, 6, opts.page, anchor)
    branches["items"] = [
        dict(root=d, related=page(visible[d["id"]], 5, opts.children.get(d["id"]), opts.focus))
        for d in branches["items"]
    ]
    return dict(result, branches=branches)
