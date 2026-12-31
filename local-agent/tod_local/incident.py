"""Explain verified alert scope without sending identifiers or reports to a model."""

from datetime import datetime, timedelta
from uuid import UUID


# The model can choose emphasis. Both variants must agree with the recorded scope.
EXPLANATIONS = {
    "single": (
        "One device reported offline.",
        "The offline alert involved one device.",
    ),
    "multi": (
        "Several devices reported offline together.",
        "The offline alerts affected multiple devices.",
    ),
    "path": (
        "Remote SNMP failed despite a recent health reading.",
        "Device health was sampled recently. The remote SNMP check failed.",
    ),
    "gap": (
        "Remote SNMP failed without recent health evidence.",
        "Device reachability is uncertain after a remote SNMP failure.",
    ),
}
TIMING = {
    "maintenance_at": "Scheduled maintenance covered the alert.",
    "firmware_at": "A firmware job overlapped the alert.",
    "change_at": "A configuration difference was recorded near the alert.",
}


def explain(row, generate=None):
    count = row["affected"]
    if (
        type(count) is not int
        or count < 1
        or row["kind"] not in ("offline", "remote_snmp")
    ):
        raise ValueError("Invalid incident facts")
    health = row["health_at"]
    recent = health is not None and timedelta(0) <= datetime.fromisoformat(
        row["cutoff"]
    ) - datetime.fromisoformat(health) <= timedelta(seconds=60)
    if row["kind"] == "offline":
        finding = "multi" if count > 1 else "single"
    else:
        finding = "path" if recent else "gap"
    timing = [message for field, message in TIMING.items() if row[field]]
    result = dict(
        finding=finding,
        affected=count,
        confidence="observed",
        cause="unknown",
        explanation=EXPLANATIONS[finding][0],
        correlations=timing,
        attempts=0,
    )
    if generate is None:
        return result
    facts = f"Alert: {row['kind']}. Distinct affected devices: {count}. Health sample within 60 seconds: {recent}."
    options = [(key, line) for key, lines in EXPLANATIONS.items() for line in lines]
    for attempt in (1, 2):
        result["attempts"] = attempt
        prompt = (
            "Choose one accurate explanation. Correlation never proves cause. Answer with one digit only.\n"
            + facts
            + " "
            + " ".join(timing)
            + "\n"
            + "\n".join(f"{i}. {line}" for i, (_, line) in enumerate(options, 1))
        )
        try:
            answer = generate(prompt).strip()
        except (OSError, ValueError, EOFError):
            break
        if answer in {str(i) for i in range(1, len(options) + 1)}:
            selected, line = options[int(answer) - 1]
            if selected == finding:
                result.update(explanation=line, model_verified=True)
                return result
        # Retry with just the relevant monitoring path and no change records.
        options = options[:4] if row["kind"] == "offline" else options[4:]
        timing = []
    result["model_verified"] = False
    return result


def review(client, alert, generate=None, device=None):
    alert = str(UUID(alert))
    path = "evidence/incidents/" + alert
    row = client.get(path)
    if (
        row["tenant_id"] != client.tenant
        or row["id"] != alert
        or (device and row["device_id"] != device)
    ):
        raise ValueError("Unexpected incident identity")
    row["source"] = client.base + path
    row["assessment"] = explain(row, generate)
    if "resolutions" in row:
        row["resolutions"] = client.decode_history(
            dict(tenant_id=client.tenant, items=row["resolutions"])
        )
    return row
