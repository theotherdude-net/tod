"""Render exact broker publication grants to stdout without changing the broker."""

import asyncio
import json
from uuid import UUID

from app.services.collector_control import snapshot


async def render(db) -> str:
    bindings = json.loads(await snapshot(db))["bindings"]
    subjects = ["telemetry.health.main", "$JS.ACK.TELEMETRY_RAW.raw_main.>"]
    for row in bindings:
        tenant, binding = UUID(row["tenant_id"]), UUID(row["id"])
        kind = "flows" if row["protocol"] == "flow" else "events"
        if row["protocol"] in ("syslog", "trap", "flow"):
            subjects.append(f"telemetry.{kind}.main.{tenant}.{binding}")
    return "collector_publish = " + json.dumps(subjects)


async def main():
    from app.database import engine

    try:
        async with engine.connect() as db:
            print(await render(db))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
