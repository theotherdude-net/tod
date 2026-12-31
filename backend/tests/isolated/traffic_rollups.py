"""Run in a migrated test database. All synthetic counters roll back."""

import asyncio
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import text

from app.database import AdminAsyncSessionLocal
from app.services.traffic_rollups import _BUILD, chart_sql


async def main():
    async with AdminAsyncSessionLocal() as db:
        base = await db.scalar(text("SELECT time_bucket('15 minutes',now())-interval '2 hours'"))
        args = dict(
            tenant_id=uuid4(),
            device_id=uuid4(),
            start=base - timedelta(seconds=30),
            end=base + timedelta(minutes=31),
            bucket=timedelta(minutes=15),
        )
        await db.execute(
            text(
                "CREATE TEMP TABLE interface_metrics (LIKE public.interface_metrics) ON COMMIT DROP"
            )
        )
        await db.execute(
            text("CREATE TEMP TABLE traffic_windows (LIKE public.traffic_windows) ON COMMIT DROP")
        )
        await db.execute(
            text(
                "CREATE TEMP TABLE interface_rollups (LIKE public.interface_rollups) ON COMMIT DROP"
            )
        )
        await db.execute(
            text("""
            INSERT INTO interface_metrics(time,tenant_id,device_id,interface,rx_bytes,tx_bytes)
            VALUES (:time,:tenant_id,:device_id,'ether1',:rx,:tx)
        """),
            [
                args | dict(time=base + timedelta(seconds=t), rx=rx, tx=tx)
                for t, rx, tx in [
                    (-20, 0, 0),
                    (0, 100, 200),
                    (10, 100, 200),
                    (20, 10, 1),
                    (890, 20, 2),
                    (900, 4000, 1),
                    (960, 4010, 10),
                    (1801, 4100, 100),
                ]
            ],
        )
        query = text(chart_sql(""))
        raw = (await db.execute(query, args)).all()
        assert len(raw) == 3 and raw[1].max_rx_bps == 3184
        for b in [base, base + timedelta(minutes=15)]:
            await db.execute(text("INSERT INTO traffic_windows VALUES (:b)"), {"b": b})
            await db.execute(_BUILD, {"b": b})
            assert (await db.execute(query, args)).all() == raw
        await db.rollback()
        print("Partial windows, boundary spike, zero and resets passed")


if __name__ == "__main__":
    asyncio.run(main())
