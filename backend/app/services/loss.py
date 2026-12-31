"""Loss TOD counted for one organization: one query for every answer that lists it."""

from sqlalchemy import text

KINDS = ("collector_drop", "agent_drop", "consumer_drop", "storage_limit")
# The most periods one answer lists, newest first. A screen shows a handful.
MOST = 50
# Loss recorded against a device is that sender's. Loss with no device, such as the storage
# limit, is the organization's and is listed with every sender. Another device's loss is
# listed only when no device is named and the caller asks for every device's.
WHERE = """tenant_id=:t AND stream=ANY(:sources) AND kind=ANY(:loss)
    AND coalesce(ended_at,started_at)>=:since AND started_at<=:until
    AND (device_id IS NULL OR device_id=:device
         OR (CAST(:every AS boolean) AND CAST(:device AS uuid) IS NULL))"""
LIST = text(f"""SELECT stream,started_at,ended_at,dropped_samples,reason,device_id
    FROM ingest_gaps WHERE {WHERE} ORDER BY started_at DESC,stream,id LIMIT :most""")


def within(tenant, sources, device, since, until, every=False) -> dict:
    """What `WHERE` needs. `every` lists each device's loss when no device is named."""
    return dict(
        t=tenant, sources=list(sources), loss=list(KINDS), device=device,
        since=since, until=until, every=every, most=MOST,
    )  # fmt: skip


async def gaps(db, p: dict) -> list[dict]:
    """The periods of loss that `within` describes, as every answer spells them."""
    return [
        dict(
            source=g.stream,
            dropped=g.dropped_samples,
            reason=g.reason,
            scope="exporter" if g.device_id else "organization",
            device_id=g.device_id,
        )
        | {"from": g.started_at, "to": g.ended_at}
        for g in (await db.execute(LIST, p)).all()
    ]
