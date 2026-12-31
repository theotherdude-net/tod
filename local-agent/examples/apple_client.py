"""Connect the on-device test binary to one operator-selected MCP stdio server."""

import asyncio
import json
import re
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(binary, release, command, *args):
    if not re.fullmatch(r"[67](?:\.[0-9]+){1,3}", release):
        raise ValueError("Expected a numeric release")
    server = StdioServerParameters(command=command, args=list(args))
    async with (
        stdio_client(server) as (reader, writer),
        ClientSession(reader, writer) as client,
    ):
        await client.initialize()
        child = await asyncio.create_subprocess_exec(
            binary,
            release,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            if await child.stdout.readline() != b"READ\n":
                raise RuntimeError("The model did not request evidence")
            response = await client.call_tool("memory", {"term": release, "limit": 50})
            if response.isError:
                raise RuntimeError("Memory read failed")
            result = response.structuredContent or json.loads(response.content[0].text)
            if result["more"]:
                raise RuntimeError("Narrow the evidence query")
            jobs = [
                r
                for r in result["items"]
                if r["kind"] == "firmware"
                and r["facts"].get("version") == release
                and r["facts"].get("status") == "completed"
            ]
            hosts = [r["hostname"] for r in jobs]
            if len(hosts) > 20 or any(
                not re.fullmatch(r"[a-zA-Z0-9._ -]{1,64}", h) for h in hosts
            ):
                raise RuntimeError("Outside the bounds of this example")
            child.stdin.write(
                (
                    json.dumps({"version": release, "completed_jobs": hosts}) + "\n"
                ).encode()
            )
            await child.stdin.drain()
            child.stdin.close()
            line = await child.stdout.readline()
            if await child.wait() or not line:
                raise RuntimeError("Foundation Models could not answer")
            answer = json.loads(line)
            if answer.get("count") != len(hosts) or sorted(
                answer.get("devices", [])
            ) != sorted(hosts):
                raise RuntimeError("Answer did not match source records")
            print(
                json.dumps(
                    dict(
                        verified=answer,
                        observed_at=result["observed_at"],
                        sources=[r["source"] for r in jobs],
                        limits=result["gaps"],
                    )
                )
            )
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()


async def main():
    async with asyncio.timeout(100):
        await run(*sys.argv[1:])


if __name__ == "__main__":
    asyncio.run(main())
