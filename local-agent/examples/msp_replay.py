"""Paired outage replay. Use only with the synthetic msp_outages.sql lab."""

import asyncio
import json
import re
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from tod_local.client import Client
from tod_local.msp import roster

# Freeze the rubric before running either model. Classify the supported symptom,
# never a root cause. No free text from an operator reaches the worker.
CHOICES = [
    "DNS-specific symptoms with working IP connectivity",
    "WAN link outage",
    "insufficient evidence about the device because monitoring is missing",
    "AP lost power",
    "radio quality issue with normal wired service",
    "packet loss beyond Wi-Fi",
    "backup access denied on reachable device",
]
EXPECTED = {"north": [1, 3, 5, 7], "south": [2, 4, 6, 3]}


async def main(path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tod_local.cli", "agent", "msp", "--config", path],
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[1])},
    )
    async with stdio_client(params) as pipes, ClientSession(*pipes) as m:
        await m.initialize()
        assert {t.name for t in (await m.list_tools()).tools} == {
            "site_aliases",
            "site_evidence",
        }
        result = await m.call_tool(
            "site_evidence", {"sites": list(EXPECTED), "term": "trial"}
        )
        assert not result.isError
        groups = (result.structuredContent or json.loads(result.content[0].text))[
            "sites"
        ]
        assert [g["alias"] for g in groups] == list(EXPECTED)
        for g in groups:
            client = Client(roster(path)[g["alias"]])
            assert len(g["items"]) == 12 and not g["more"]
            assert g["tenant"] == client.tenant and g["site"] == client.config["site"]
            trials = [[] for _ in range(4)]
            for row in g["items"]:
                route = f"sites/{g['site']}/msp/evidence"
                assert row["source"] == client.base + route + "?record_id=" + row["id"]
                direct = client.get(route, record_id=row["id"])["items"]
                assert any(
                    d["at"] == row["at"] and d["facts"] == row["facts"] for d in direct
                )
                match = re.fullmatch(
                    r"trial([1-4])_([a-z_]{1,40})", row["facts"]["metric"]
                )
                assert match and row["kind"] == "alert"
                trials[int(match[1]) - 1].append(match[2].replace("_", " "))
            for i, signals in enumerate(trials):
                assert len(signals) == 3
                prompt = (
                    "Select the best supported assessment from these simultaneous network observations. "
                    "Do not assume missing measurements mean the device is down. Return only the option number.\n"
                    + "\n".join(f"{k}. {s}" for k, s in enumerate(CHOICES, 1))
                    + "\nObservations: "
                    + ", ".join(sorted(signals))
                    + "\nOption:"
                )
                print(
                    json.dumps(
                        dict(
                            case=g["alias"] + str(i + 1),
                            expected=EXPECTED[g["alias"]][i],
                            prompt=prompt,
                        )
                    )
                )


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
