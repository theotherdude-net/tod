"""Frozen synthetic rubric. Never send expected answers or case IDs to the model."""

import json
from itertools import combinations
from collections import Counter
from statistics import median
from tod_local.assessment import assess

# Positive observations, ambiguous symptoms, and counterfactual controls.
SCENARIOS = [
    ("dns", "dns_timeout external_ip_ok gateway_ping_ok"),
    ("wan", "wan_carrier_lost external_ip_timeout dns_timeout"),
    ("power", "ap_poll_missing ap_power_off gateway_poll_ok"),
    ("radio", "wifi_retry_high wired_latency_normal radio_noise_high"),
    ("loss", "wifi_retry_high wired_packet_loss wan_packet_loss"),
    ("permission", "backup_failed router_reachable export_permission_denied"),
    ("upstream", "offline upstream_offline"),
    ("identity", "certificate_changed"),
    ("ssh", "ssh_host_key_changed"),
    ("unknown", "ap_poll_missing gateway_poll_missing agent_heartbeat_lost"),
    ("unknown", "backup_failed router_no_samples agent_no_samples"),
    ("unknown", "external_ip_ok external_ip_timeout dns_timeout"),
    ("unknown", "backup_failed router_reachable"),
    ("unknown", "ap_poll_missing gateway_poll_ok"),
    ("unknown", "wan_carrier_lost wan_carrier_ok"),
    ("unknown", "wired_packet_loss agent_heartbeat_lost"),
    ("unknown", "ap_power_off ap_power_on"),
    ("unknown", "dns_timeout external_ip_timeout"),
    ("unknown", "radio_noise_high wifi_retry_high"),
    ("unknown", "router_reachable offline upstream_offline"),
]
CONTEXT = [
    "status",
    "radio_fault",
    "radio_loss",
    "gateway_ping_ok",
    "uplink_down",
    "ap_poll_missing",
]


# Separate from the original 120 cases. Include unrelated observations and
# competing explanations. Expected results stay outside the model prompt.
HOLDOUT = [
    (
        "radio",
        "radio_noise_high wired_latency_normal wifi_retry_high gateway_ping_ok radio_fault",
    ),
    ("upstream", "offline upstream_offline wifi_retry_high radio_loss"),
    ("radio", "wired_latency_normal wifi_retry_high radio_noise_high wan_carrier_ok"),
    ("upstream", "upstream_offline offline ap_poll_missing gateway_poll_missing"),
    ("wan", "wan_carrier_lost radio_noise_high gateway_poll_missing"),
    ("loss", "wired_packet_loss radio_noise_high wifi_retry_high"),
    (
        "unknown",
        "wifi_retry_high radio_noise_high wired_latency_normal offline upstream_offline",
    ),
    ("unknown", "offline upstream_offline ap_power_off"),
    (
        "unknown",
        "radio_noise_high wired_latency_normal wifi_retry_high agent_heartbeat_lost",
    ),
    (
        "unknown",
        "wifi_retry_high radio_noise_high wired_latency_normal wired_packet_loss",
    ),
    ("unknown", "gateway_poll_missing ap_poll_missing radio_loss"),
    ("unknown", "radio_fault offline gateway_poll_ok"),
    (
        "unknown",
        "wan_carrier_lost wifi_retry_high radio_noise_high wired_latency_normal",
    ),
    ("unknown", "radio_fault gateway_ping_ok wifi_retry_high"),
    ("threshold", "memory_used_pct cpu_load radio_loss"),
    ("threshold", "temperature disk_used_pct ap_poll_missing"),
]


def cases(holdout=False):
    if holdout:
        for expected, base in HOLDOUT:
            yield expected, set(base.split())
        return
    for expected, base in SCENARIOS:
        signals = set(base.split())
        extra = [x for x in CONTEXT if x not in signals]
        for additions in [(), *((x,) for x in extra), *combinations(extra, 2)][:6]:
            yield expected, signals.union(additions)


def benchmark(generate, replay=None, holdout=False):
    counts = Counter()
    seconds = []

    def ask(prompt):
        output = generate(prompt)
        seconds.append(output["seconds"])
        return output["answer"]

    fixtures = list(cases(holdout))
    if replay:
        with open(replay) as source:
            rows = [json.loads(line) for line in source]
        assert len(rows) == len(fixtures)
    for i, (expected, signals) in enumerate(fixtures):
        if replay:
            observed = rows[i]["signals"]
            if set(observed) != signals | (
                set() if "offline" in signals else {"online"}
            ):
                raise ValueError(f"Unexpected signals for scenario {i}")
            signals = observed
        result = assess(signals, generate=ask)
        counts["cases"] += 1
        counts["correct"] += result["finding"] == expected
        counts["unsupported"] += result["finding"] not in ("unknown", expected)
        counts["unknown_expected"] += expected == "unknown"
        counts["abstained"] += result["finding"] == "unknown"
        if result["attempts"]:
            counts["model_cases"] += 1
            counts["first_correct"] += result.get("first_supported", False)
            counts["retry"] += result["attempts"] == 2
            counts["accepted"] += result.get("model_verified", False)
        if counts["cases"] % 12 == 0 or counts["cases"] == len(fixtures):
            print(json.dumps(counts), flush=True)
    if seconds:
        print("median seconds per generation", median(seconds))
    if counts["correct"] != counts["cases"] or counts["accepted"] == 0:
        raise SystemExit(1)


if __name__ == "__main__":
    import argparse
    from tod_local.offline import worker

    parser = argparse.ArgumentParser()
    parser.add_argument("python")
    parser.add_argument("model")
    parser.add_argument("replay", nargs="?")
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    with worker(args.python, args.model) as generate:
        benchmark(generate, args.replay, args.holdout)
