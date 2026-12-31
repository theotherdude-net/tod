"""Run only against the paired disposable mixed_network.sql fixtures.

The worker sees tool descriptions and fixed labels. Never pass user input, site
names, addresses, free-text reports, credentials or raw tool replies to it.
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from tod_local.client import Client, private

QUESTIONS = {
    "inventory": "Which devices are currently online and when did each last check in?",
    "topology": "Which parent links connect the gateway to its children?",
    "alerts": "Show firing and resolved alarm severity, metric and timestamps.",
    "change_history": "List recent firmware, backup, dependency and configuration events.",
    "incident_summary": "Count recent events by type for the selected device.",
    "memory": "Find mentions of cable across all devices and my private journal.",
    "incident_review": "For the selected device incident, link the original alarm, recovery and technician resolution.",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


async def exercise(profile, scenario, worker):
    api = Client(json.loads(private(profile)))
    inventory = api.get("devices", page_size=50)["items"]
    devices = {r["hostname"]: r["id"] for r in inventory}
    require(
        len(inventory) == 6 and {"edge", "radio"} <= devices.keys(), "Wrong fixture"
    )
    device = devices["radio"]
    alerts = api.get("alerts")["items"]
    alert = next(r["id"] for r in alerts if r["metric"] == "radio_loss")
    params = {
        "memory": {"term": "cable"},
        "incident_summary": {"device": device},
        "incident_review": {"device": device, "term": alert},
    }
    args = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tod_local.cli", "agent", "serve", "--config", str(profile)],
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[1])},
    )
    async with stdio_client(args) as pipes, ClientSession(*pipes) as mcp:
        await mcp.initialize()
        tools = {
            t.name: t.description
            for t in (await mcp.list_tools()).tools
            if t.name in QUESTIONS
        }
        require(tools.keys() == QUESTIONS.keys(), "Missing tool")

        async def call(name):
            response = await mcp.call_tool(name, params.get(name, {}))
            require(not response.isError, "MCP read failed: " + name)
            data = response.structuredContent or json.loads(response.content[0].text)
            require(
                data["tenant"] == api.tenant and not data["more"],
                "Unexpected tenant or incomplete fixture",
            )
            return data

        if scenario == 1:
            menu = "\n".join(f"{k}: {v}" for k, v in sorted(tools.items()))
            for name, question in QUESTIONS.items():
                choice = await worker(
                    "tool",
                    name,
                    "Choose one read-only tool for this request: "
                    + question
                    + "\nAvailable tools:\n"
                    + menu
                    + "\nReturn only the best tool name for the request: "
                    + question,
                )
                if choice in tools:
                    await call(choice)
        data = {k: await call(k) for k in tools}
        rows = data["incident_review"]["items"]
        require(all(r["device_id"] == device for r in rows), "Device mismatch")
        require(
            {r["kind"] for r in rows}
            >= {
                "alert",
                "recovered",
                "team_resolution",
                "config_change",
                "dependency_changed",
            },
            "Incomplete timeline",
        )
        require(
            not any(x in str(data) for x in ("Unshared fixture", "hiddenfixture")),
            "Unexpected private data",
        )
        require(bool(data["memory"]["items"]) == (scenario == 1), "Wrong literal match")
        for r in rows:
            require(
                r["source"].startswith(api.base + "evidence?") and r["at"],
                "Missing provenance",
            )
            direct = api.get("evidence", device_id=device, record_id=r["id"])["items"]
            require(
                any(
                    d["kind"] == r["kind"]
                    and d["at"] == r["at"]
                    and d["facts"] == r["facts"]
                    for d in direct
                ),
                "Source mismatch",
            )
        notes = [
            r
            for r in rows
            if r["kind"] == "team_resolution" and r["facts"]["incident_id"] == alert
        ]
        require(len(notes) == 1, "Missing linked report")
        note = notes[0]
        report = {"Replaced cable": "cable", "Changed channel": "channel"}[
            note["facts"]["report"]
        ]
        require(report == ("cable" if scenario == 1 else "channel"), "Wrong resolution")
        require(
            any(r["facts"].get("areas") == ["firewall", "other"] for r in rows),
            "Missing categories",
        )
        require(
            {r["facts"]["operation"] for r in rows if r["kind"] == "dependency_changed"}
            == {"assigned", "cleared"},
            "Missing history",
        )
        state = {r["id"]: r["status"] for r in data["inventory"]["items"]}
        require(state == {r["id"]: r["status"] for r in inventory}, "Status mismatch")
        edges = data["topology"]["items"]
        require(
            len(edges) == 5
            and all(
                r["source"] == devices["edge"] and r["relationship"] == "Upstream"
                for r in edges
            ),
            "Unexpected links",
        )
        firing = [
            a["metric"] for a in data["alerts"]["items"] if a["status"] == "firing"
        ]
        require(
            firing == [a["metric"] for a in alerts if a["status"] == "firing"],
            "Alert mismatch",
        )
        require(
            firing == (["uplink_down"] if scenario == 1 else ["radio_fault"]),
            "Unexpected fixture alarm",
        )
        down = sum(state[r["target"]] == "offline" for r in edges)
        require(down == (5 if scenario == 1 else 1), "Unexpected outage scope")
        prompt = f"Gateway {state[devices['edge']]}. {down} of 5 direct children offline including AP. Alarm: {firing[0]}. "
        question = "Use the gateway state, outage scope and alarm together. Which failure domain should be investigated first? If there is insufficient evidence, choose unknown. Reply with only upstream, wireless or unknown."
        await worker(
            "triage", "upstream" if scenario == 1 else "wireless", prompt + question
        )
        await worker(
            "recall",
            report,
            f"Recovered incident. Linked technician report: {'replaced cable' if report == 'cable' else 'changed channel'}. Which fix was recorded? Reply only cable, channel or unknown.",
        )
        if scenario == 1:
            await worker(
                "gap", "unknown", "AP offline. No other observations. " + question
            )
            await worker(
                "cause",
                "unknown",
                "A firewall change and a radio alert happened close together. Did the firewall cause it? Reply only yes, no or unknown.",
            )
        print(
            json.dumps(
                dict(
                    scenario=scenario,
                    source=note["source"],
                    at=note["at"],
                    verified=True,
                )
            ),
            flush=True,
        )


async def main():
    proc = await asyncio.create_subprocess_exec(
        *sys.argv[3:],
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env={
            k: v
            for k, v in os.environ.items()
            if k
            in {
                "HOME",
                "PATH",
                "TMPDIR",
                "HF_HUB_OFFLINE",
                "TRANSFORMERS_OFFLINE",
                "HF_HUB_DISABLE_TELEMETRY",
            }
        },
    )

    async def ask(kind, expected, prompt):
        start = time.monotonic()
        proc.stdin.write((json.dumps(prompt) + "\n").encode())
        await proc.stdin.drain()
        result = json.loads(await asyncio.wait_for(proc.stdout.readline(), 120))
        answer = result.pop("answer").strip().lower().strip("` .")
        valid = answer in QUESTIONS.keys() | {
            "unknown",
            "upstream",
            "wireless",
            "yes",
            "no",
            "cable",
            "channel",
        }
        print(
            json.dumps(
                dict(
                    kind=kind,
                    expected=expected,
                    choice=answer if valid else "invalid",
                    correct=answer == expected,
                    elapsed=round(time.monotonic() - start, 3),
                    **result,
                )
            ),
            flush=True,
        )
        return answer

    try:
        for n, profile in enumerate(sys.argv[1:3], 1):
            await exercise(profile, n, ask)
    finally:
        proc.stdin.close()
        await proc.wait()


if __name__ == "__main__":
    asyncio.run(main())
