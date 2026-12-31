"""Read a single alert through MCP. Only fixed event labels reach inference."""

import asyncio
import json
import sys
from uuid import UUID

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def review(device, alert, command, *args):
    alert = str(UUID(alert))
    async with (
        stdio_client(StdioServerParameters(command=command, args=list(args))) as pipes,
        ClientSession(*pipes) as client,
    ):
        await client.initialize()
        response = await client.call_tool(
            "incident_review", {"device": str(UUID(device)), "term": alert, "limit": 50}
        )
        if response.isError:
            raise RuntimeError("Incident read failed")
        data = response.structuredContent or json.loads(response.content[0].text)
    if data["more"]:
        raise ValueError("Incomplete page")
    events = [
        row
        for row in reversed(data["items"])
        if row["id"] == alert
        and row["device_id"] == device
        and row["kind"] in ("alert", "recovered")
    ]
    if not any(r["kind"] == "alert" for r in events):
        raise ValueError("No matching alert in this window")
    return events


if __name__ == "__main__":
    print(json.dumps(asyncio.run(review(*sys.argv[1:]))))
