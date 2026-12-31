"""The last healthy state read from the real tables as the signed-in person's database login.

Every test has two organizations. The superuser session only prepares rows.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.services import healthy_state
from app.services.healthy_state import SPAN, config_at, last_healthy

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

# A whole minute a day ago: inside every retention, and exact when compared.
BEFORE = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(days=1)


def at(minutes):
    return BEFORE + timedelta(minutes=minutes)


async def samples(db, tenant, device, start, stop, value=5):
    """One sample a minute from minute `start` to minute `stop`. `value` None is an empty row."""
    await db.execute(
        text("""INSERT INTO health_metrics (time,device_id,tenant_id,cpu_load)
            SELECT g,CAST(:d AS uuid),CAST(:t AS uuid),CAST(:v AS smallint) FROM generate_series(CAST(:a AS timestamptz),
                CAST(:b AS timestamptz), interval '1 minute') g"""),
        dict(d=device, t=tenant, a=at(start), b=at(stop), v=value),
    )


async def alert(db, tenant, device, fired, resolved=None, metric="offline"):
    await db.execute(
        text("""INSERT INTO alert_events (device_id,tenant_id,status,severity,metric,fired_at,
                resolved_at) VALUES (:d,:t,:s,'critical',:m,:f,:r)"""),
        dict(
            d=device,
            t=tenant,
            m=metric,
            f=at(fired),
            r=None if resolved is None else at(resolved),
            s="firing" if resolved is None else "resolved",
        ),
    )


async def maintenance(db, tenant, start, stop, devices=()):
    await db.execute(
        text("""INSERT INTO maintenance_windows (tenant_id,name,device_ids,start_at,end_at)
            VALUES (:t,'planned work',CAST(:ids AS jsonb),:a,:b)"""),
        dict(
            t=tenant, ids="[" + ",".join(f'"{d}"' for d in devices) + "]", a=at(start), b=at(stop)
        ),
    )


async def gap(db, tenant, device, start, stop=None):
    await db.execute(
        text("""INSERT INTO ingest_gaps (kind,tenant_id,device_id,stream,started_at,ended_at,reason)
            VALUES ('publish_failure',:t,:d,'metrics',:a,:b,'bus unavailable')"""),
        dict(t=tenant, d=device, a=at(start), b=None if stop is None else at(stop)),
    )


async def snapshot(db, tenant, device, minutes):
    id = uuid.uuid4()
    await db.execute(
        text("""INSERT INTO router_config_snapshots (id,device_id,tenant_id,config_text,
                sha256_hash,collected_at) VALUES (:i,:d,:t,'ciphertext',:h,:c)"""),
        dict(i=id, d=device, t=tenant, h=uuid.uuid4().hex * 2, c=at(minutes)),
    )
    return id


@pytest_asyncio.fixture
async def two(admin_session, create_test_tenant, create_test_device, app_session_factory):
    """Two organizations, each with a device at the same address, and a way to read as each."""
    db = admin_session
    ours, theirs = await create_test_tenant(db), await create_test_tenant(db)
    mine = await create_test_device(db, ours.id, ip_address="192.0.2.31")
    other = await create_test_device(db, theirs.id, ip_address="192.0.2.31")
    spare = await create_test_device(db, ours.id, ip_address="192.0.2.32")

    class Two:
        pass

    t = Two()
    t.db, t.ours, t.theirs, t.mine, t.other = db, ours.id, theirs.id, mine.id, other.id
    t.spare = spare.id

    async def read(tenant, device, before=BEFORE):
        await db.commit()
        async with app_session_factory(str(tenant)) as session:
            assert await session.scalar(text("SELECT current_user")) == "app_user"
            return await last_healthy(session, tenant, device, before)

    async def config(tenant, device, when, kept_since):
        await db.commit()
        async with app_session_factory(str(tenant)) as session:
            assert await session.scalar(text("SELECT current_user")) == "app_user"
            return await config_at(session, tenant, device, when, kept_since)

    t.read, t.config = read, config
    try:
        yield t
    finally:
        await db.rollback()
        await db.execute(
            text("DELETE FROM health_metrics WHERE tenant_id = ANY(:t)"), {"t": [t.ours, t.theirs]}
        )
        await db.commit()


async def test_each_organization_gets_its_own_answer_for_its_own_device(two):
    """Same address, different history: ours is healthy now, theirs was healthy an hour ago."""
    await samples(two.db, two.ours, two.mine, -120, 0)
    await samples(two.db, two.theirs, two.other, -120, 0)
    await alert(two.db, two.theirs, two.other, -60)

    ours = await two.read(two.ours, two.mine)
    theirs = await two.read(two.theirs, two.other)
    assert (ours["window"], ours["reason"]) == (dict(start=at(-30), end=at(0)), None)
    assert theirs["window"] == dict(start=at(-90), end=at(-60))
    assert ours["interval_s"] == 60
    assert ours["searched_from"] == BEFORE - SPAN


async def test_another_organization_device_is_not_found(two):
    await samples(two.db, two.theirs, two.other, -120, 0)
    await samples(two.db, two.ours, two.mine, -120, 0)
    assert await two.read(two.ours, two.other) is None
    assert await two.read(two.theirs, two.mine) is None
    assert (await two.read(two.ours, two.mine))["window"] is not None


async def test_every_statement_names_the_organization(two):
    """Read as the superuser, whom no row policy restrains, so only the statements' own
    conditions can keep the other organization's rows out. Its samples for our device are not
    evidence, and its alert, gap and maintenance do not count against our device."""
    await samples(two.db, two.ours, two.mine, -120, 0)
    await samples(two.db, two.theirs, two.other, -120, 0)
    await alert(two.db, two.theirs, two.mine, -100)
    await gap(two.db, two.theirs, two.mine, -100)
    await maintenance(two.db, two.theirs, -100, 100)
    await maintenance(two.db, two.theirs, -100, 100, devices=[two.mine])
    await two.db.commit()
    found = await last_healthy(two.db, two.ours, two.mine, BEFORE)
    assert found["window"] == dict(start=at(-30), end=at(0))
    assert await last_healthy(two.db, two.ours, two.other, BEFORE) is None

    # The other way round: samples stored under the wrong organization prove nothing.
    await two.db.execute(text("DELETE FROM health_metrics WHERE device_id=:d"), {"d": two.mine})
    await samples(two.db, two.theirs, two.mine, -120, 0)
    await two.db.commit()
    assert (await last_healthy(two.db, two.ours, two.mine, BEFORE))[
        "reason"
    ] == "too_little_history"
    # Their own maintenance for every device does count against their own device.
    theirs = await last_healthy(two.db, two.theirs, two.other, BEFORE)
    assert theirs["reason"] == "never_healthy"


async def test_the_recorded_problems_of_our_own_organization_do_count(two):
    """The same rows as above under our organization move or remove the window."""
    await samples(two.db, two.ours, two.mine, -300, 0)
    await samples(two.db, two.theirs, two.other, -300, 0)
    await gap(two.db, two.ours, two.mine, -20, -15)
    assert (await two.read(two.ours, two.mine))["window"] == dict(start=at(-50), end=at(-20))
    await maintenance(two.db, two.ours, -60, -40, devices=[two.mine])
    assert (await two.read(two.ours, two.mine))["window"] == dict(start=at(-90), end=at(-60))
    await maintenance(two.db, two.ours, -150, -55)
    await alert(two.db, two.ours, two.mine, -200, -160, metric="cpu_load")
    assert (await two.read(two.ours, two.mine))["window"] == dict(start=at(-230), end=at(-200))
    await alert(two.db, two.ours, two.mine, -400)
    assert (await two.read(two.ours, two.mine))["reason"] == "never_healthy"
    assert (await two.read(two.theirs, two.other))["window"] == dict(start=at(-30), end=at(0))


async def test_another_device_of_ours_and_a_recovery_row_are_not_problems(two):
    """Maintenance, an alert and a gap for a second device of our own organization."""
    await samples(two.db, two.ours, two.mine, -120, 0)
    await samples(two.db, two.theirs, two.other, -120, 0)
    await maintenance(two.db, two.ours, -100, 100, devices=[two.spare])
    await alert(two.db, two.ours, two.spare, -100)
    await gap(two.db, two.ours, two.spare, -100)
    await alert(two.db, two.ours, two.mine, -10, -10)
    assert (await two.read(two.ours, two.mine))["window"] == dict(start=at(-30), end=at(0))
    assert (await two.read(two.theirs, two.other))["window"] == dict(start=at(-30), end=at(0))


async def test_a_gap_in_the_stored_samples_is_never_healthy(two):
    """No alert was recorded for either device. Ours lost five minutes of samples."""
    await samples(two.db, two.ours, two.mine, -120, -16)
    await samples(two.db, two.ours, two.mine, -10, 0)
    await samples(two.db, two.theirs, two.other, -120, 0)
    assert (await two.read(two.ours, two.mine))["window"] == dict(start=at(-46), end=at(-16))
    assert (await two.read(two.theirs, two.other))["window"] == dict(start=at(-30), end=at(0))


async def test_rows_without_a_value_are_not_samples(two):
    """A poll whose health read failed stores an empty row. It is not evidence."""
    await samples(two.db, two.ours, two.mine, -120, 0, value=None)
    await samples(two.db, two.theirs, two.other, -120, 0)
    assert (await two.read(two.ours, two.mine))["reason"] == "too_little_history"
    assert (await two.read(two.theirs, two.other))["reason"] is None


async def test_a_kind_of_device_that_stores_no_samples_says_so(two):
    """Neither device has a sample. The polled router has too little history. The device read
    through SNMP with nothing stored has no status history, whatever alerts it has."""
    await two.db.execute(
        text("UPDATE devices SET device_type='snmp' WHERE id=:d"), {"d": two.other}
    )
    await alert(two.db, two.theirs, two.other, -500, -400)
    assert (await two.read(two.ours, two.mine))["reason"] == "too_little_history"
    assert (await two.read(two.theirs, two.other))["reason"] == "no_status_history"


async def test_samples_under_another_organization_do_not_make_a_kind_sampled(two):
    """Read as the superuser. Our device has samples only under the other organization."""
    for device in (two.mine, two.other):
        await two.db.execute(
            text("UPDATE devices SET device_type='snmp' WHERE id=:d"), {"d": device}
        )
    await samples(two.db, two.theirs, two.mine, -120, 0)
    await samples(two.db, two.theirs, two.other, -120, 0)
    await two.db.commit()
    assert (await last_healthy(two.db, two.ours, two.mine, BEFORE))["reason"] == "no_status_history"
    theirs = await last_healthy(two.db, two.theirs, two.other, BEFORE)
    assert theirs["window"] == dict(start=at(-30), end=at(0))


async def test_a_device_of_another_kind_that_does_store_samples_is_judged_by_them(two):
    for device in (two.mine, two.other):
        await two.db.execute(
            text("UPDATE devices SET device_type='snmp' WHERE id=:d"), {"d": device}
        )
    await samples(two.db, two.ours, two.mine, -120, 0)
    old = -SPAN.days * 1440
    await samples(two.db, two.theirs, two.other, old - 200, old - 100)
    assert (await two.read(two.ours, two.mine))["window"] == dict(start=at(-30), end=at(0))
    # Samples exist, all older than the search: the kind is sampled, the history is too short.
    assert (await two.read(two.theirs, two.other))["reason"] == "too_little_history"


async def test_reaching_a_row_limit_shortens_the_search_and_says_so(two, monkeypatch):
    """With more alerts than are read, an unread one could cover any earlier time. Nothing
    before the earliest end that was read is called healthy."""
    await samples(two.db, two.ours, two.mine, -300, 0)
    await samples(two.db, two.theirs, two.other, -300, 0)
    for device, tenant in ((two.mine, two.ours), (two.other, two.theirs)):
        await alert(two.db, tenant, device, -250, -240)
        await alert(two.db, tenant, device, -100, -90)
        await alert(two.db, tenant, device, -20)
    whole = await two.read(two.ours, two.mine)
    assert whole["window"] == dict(start=at(-50), end=at(-20))
    monkeypatch.setattr(healthy_state, "MOST_ROWS", 2)
    cut = await two.read(two.ours, two.mine)
    assert (cut["window"], cut["searched_from"]) == (dict(start=at(-50), end=at(-20)), at(-90))
    monkeypatch.setattr(healthy_state, "MOST_ROWS", 1)
    assert (await two.read(two.ours, two.mine))["reason"] == "too_little_history"

    monkeypatch.setattr(healthy_state, "MOST_ROWS", 1000)
    monkeypatch.setattr(healthy_state, "MOST_SAMPLES", 15)
    few = await two.read(two.theirs, two.other)
    assert (few["reason"], few["searched_from"]) == ("too_little_history", at(-14))


async def test_the_configuration_at_a_time_is_each_organization_own(two):
    kept = at(-90 * 1440)
    old = await snapshot(two.db, two.ours, two.mine, -3 * 1440)
    await snapshot(two.db, two.ours, two.mine, 5)
    theirs = await snapshot(two.db, two.theirs, two.other, -10)

    found = await two.config(two.ours, two.mine, BEFORE, kept)
    assert found == dict(snapshot_id=old, collected_at=at(-3 * 1440), age_s=3 * 86400, reason=None)
    assert (await two.config(two.theirs, two.other, BEFORE, kept))["snapshot_id"] == theirs
    # Another organization's device has no configuration here, as either login.
    none = dict(snapshot_id=None, collected_at=None, age_s=None, reason="none_before")
    assert await two.config(two.ours, two.other, BEFORE, kept) == none
    await two.db.commit()
    assert await config_at(two.db, two.ours, two.other, BEFORE, kept) == none
    assert (await two.config(two.ours, two.mine, at(-4 * 1440), at(-1440)))["reason"] == "expired"
