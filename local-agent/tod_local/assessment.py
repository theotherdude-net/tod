"""Classify observations. A model can select a supported summary, never add facts."""

import re
from datetime import datetime, timedelta
from uuid import UUID

from .memory import now

# Each finding needs all of its observations in the same device window.
RULES = {
    "dns": (
        "DNS failed while external IP connectivity worked.",
        {"dns_timeout", "external_ip_ok"},
    ),
    "wan": ("WAN carrier was lost.", {"wan_carrier_lost"}),
    "power": ("AP power was reported off.", {"ap_power_off"}),
    "radio": (
        "High Wi-Fi retries and radio noise with normal wired latency.",
        {"wifi_retry_high", "radio_noise_high", "wired_latency_normal"},
    ),
    "loss": ("Packet loss extends to the wired network.", {"wired_packet_loss"}),
    "permission": (
        "Export permission was denied on a reachable router.",
        {"backup_failed", "router_reachable", "export_permission_denied"},
    ),
    "upstream": (
        "The device and its recorded upstream both reported offline.",
        {"offline", "upstream_offline"},
    ),
    "identity": ("A device identity change was reported.", {"certificate_changed"}),
    "ssh": ("An SSH host key change was reported.", {"ssh_host_key_changed"}),
}
RESOURCE_METRICS = {
    "cpu_load",
    "memory_used_pct",
    "disk_used_pct",
    "temperature",
    "rx_bps",
    "tx_bps",
}
GAPS = {
    "agent_no_samples",
    "agent_heartbeat_lost",
    "router_no_samples",
    "monitoring_missing",
}
CONFLICTS = [
    {"external_ip_ok", "external_ip_timeout"},
    {"wan_carrier_lost", "wan_carrier_ok"},
    {"ap_power_off", "ap_power_on"},
    {"wired_latency_normal", "wired_packet_loss"},
    {"router_reachable", "offline"},
    {"offline", "online"},
    {"dns_ok", "dns_timeout"},
]
KNOWN = (
    RESOURCE_METRICS
    | set.union(GAPS, *CONFLICTS, *(signals for _, signals in RULES.values()))
    | {
        "ap_poll_missing",
        "gateway_poll_ok",
        "gateway_poll_missing",
        "wan_packet_loss",
        "uplink_down",
        "radio_fault",
        "radio_loss",
        "status",
        "backup_ok",
        "gateway_ping_ok",
    }
)
WINDOW = timedelta(minutes=5)


def assess(signals, gap=None, generate=None):
    signals = set(signals) & KNOWN
    if signals & GAPS:
        gap = "Monitoring coverage is missing."
    elif any(pair <= signals for pair in CONFLICTS):
        gap = "Measurements conflict."
    matches = [code for code, (_, needed) in RULES.items() if needed <= signals]
    if not gap and not matches and signals & RESOURCE_METRICS:
        return dict(
            confidence="observed",
            finding="threshold",
            attempts=0,
            summary="Active metric alerts: "
            + ", ".join(sorted(signals & RESOURCE_METRICS))
            + ".",
        )
    if gap or len(matches) != 1:
        return dict(
            confidence="insufficient",
            finding="unknown",
            summary=gap
            or (
                "Multiple symptoms need separate review."
                if matches
                else "No supported assessment."
            ),
            attempts=0,
        )
    code = matches[0]
    summary = RULES[code][0]
    result = dict(
        confidence="likely" if code in ("dns", "radio", "upstream") else "observed",
        finding=code,
        summary=summary,
        attempts=0,
    )
    if generate is None:
        return result
    options = {str(i): key for i, key in enumerate(RULES, 1)}
    prompt = (
        "Choose the directly supported observation. Return just one number, 0 if unknown.\n"
        + "\n".join(f"{i}. {RULES[key][0]}" for i, key in options.items())
        + "\nObserved: "
        + ", ".join(x.replace("_", " ") for x in sorted(signals))
    )
    for attempt in (1, 2):
        result["attempts"] = attempt
        try:
            answer = generate(prompt).strip()
        except (OSError, ValueError, TimeoutError, EOFError):
            break
        choice = options.get(answer)
        if attempt == 1:
            result["first_supported"] = choice == code
        if choice == code:
            result["model_verified"] = True
            return result
        # On retry remove unrelated context and ask for a fresh match.
        prompt = (
            prompt.split("Observed:")[0]
            + "Observed: "
            + ", ".join(
                x.replace("_", " ")
                for x in sorted(signals & set.union(*(r[1] for r in RULES.values())))
            )
            + "\nWhich numbered statement is directly documented? Number only."
        )
    result["model_verified"] = False
    return result


def fresh(value, at):
    try:
        return timedelta(0) <= at - datetime.fromisoformat(value) <= WINDOW
    except (TypeError, ValueError, OverflowError):
        return False


def snapshot(client, device):
    info = client.get("devices/" + device)
    data = client.get("alerts", device_id=device, status="firing", per_page=50)
    if info["id"] != device or any(
        item["device_id"] != device or item["tenant_id"] != client.tenant
        for item in data["items"]
    ):
        raise ValueError("Unexpected device evidence")
    at = now()
    instant = datetime.fromisoformat(at)
    signals = set()
    events = []
    opening = None
    for item in data["items"]:
        if item["status"] != "firing" or item.get("resolved_at"):
            continue
        metric = item["metric"]
        recent = fresh(item["fired_at"], instant)
        # The API orders firing events newest first. Keep agent identifiers out of prompts.
        if opening is None and (
            metric == "offline"
            or re.fullmatch(
                r"agent:[0-9a-f-]{36}:snmp:" + re.escape(device), metric or ""
            )
        ):
            opening = item["id"]
        if metric in GAPS or (
            recent and metric in KNOWN and metric not in ("online", "upstream_offline")
        ):
            signals.add(metric)
            events.append(
                dict(
                    id=item["id"],
                    metric=metric,
                    at=item["fired_at"],
                    source=client.base + "alerts?device_id=" + device,
                )
            )
    state = info["status"]
    if state in ("online", "offline") and (
        fresh(info.get("last_seen"), instant)
        or state == "offline"
        and "offline" in signals
    ):
        signals.add(state)
    gap = None
    if state not in ("online", "offline") or state not in signals:
        gap = "Device contact is stale or unknown."
    if signals & GAPS:
        gap = "Monitoring coverage is missing."
    if data["total"] != len(data["items"]):
        gap = "Active alert results are incomplete."
    return (
        dict(
            device=device,
            observed_at=at,
            last_seen=info.get("last_seen"),
            status=state,
            source=client.base + "devices/" + device,
            events=events,
            opening_alert=opening,
        ),
        signals,
        gap,
    )


def diagnose(client, device, generate=None):
    device = str(UUID(device))
    current, signals, gap = snapshot(client, device)
    result = dict(tenant=client.tenant, current=current, history=[], history_more=False)
    if "offline" in signals and "online" not in signals and not gap:
        graph = client.get("topology")
        parents = {
            str(UUID(edge["source"]))
            for edge in graph["edges"]
            if edge["target"] == device
            and edge.get("directed") is True
            and edge.get("label") in ("Upstream", "WireGuard route", "UniFi uplink")
        }
        if len(parents) == 1 and device not in parents:
            parent, observed, missing = snapshot(client, parents.pop())
            result["upstream"] = parent
            result["relationship_source"] = client.base + "topology"
            if (
                not missing
                and "offline" in observed
                and not observed & (GAPS | {"online"})
            ):
                signals.add("upstream_offline")
    # Prior recoveries are context only. Do not mix prior fixes into current signals.
    opening = current["opening_alert"]
    if opening:
        from .incident import review
        import httpx

        try:
            result["opening"] = review(
                client, opening, generate if not gap else None, device
            )
        except httpx.HTTPError:
            result["opening_unavailable"] = True
    # Keep the opening separate from the current state, even on long incidents.
    result["assessment"] = assess(
        signals, gap, None if "opening" in result else generate
    )
    result["signals"] = sorted(signals)
    result["coverage_gap"] = gap
    needed = RULES.get(result["assessment"]["finding"], ("", set()))[1]
    terms = sorted(
        signals - {"online", "upstream_offline"} - GAPS,
        key=lambda name: (name not in needed, name),
    )
    if terms:
        try:
            history = client.query("incident", device=device, term=terms[0], limit=20)
            result["history"] = [
                r for r in history["items"] if r["device_id"] == device
            ]
            result["history_more"] = history["more"]
            result["history_gaps"] = history["gaps"]
            result["history_term"] = terms[0]
        except Exception:
            result["history_gaps"] = [
                "Related history unavailable. No resolution inferred."
            ]
    return result
