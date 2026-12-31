"""Verify template dispatch with real job rows and no network devices."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.middleware.tenant_context import CurrentUser
from app.models.config_template import TemplatePushJob
from app.routers.templates import control_push
from app.services import template_service


@pytest.fixture
async def lab(admin_engine, admin_session, create_test_tenant, create_test_device, monkeypatch):
    sessions = async_sessionmaker(admin_engine, expire_on_commit=False)
    monkeypatch.setattr(template_service, "AdminAsyncSessionLocal", sessions)
    first = await create_test_tenant(admin_session)
    second = await create_test_tenant(admin_session)
    a = await create_test_device(admin_session, first.id, ip_address="192.0.2.1")
    b = await create_test_device(admin_session, first.id, ip_address="192.0.2.2")
    other = await create_test_device(admin_session, second.id, ip_address="192.0.2.1")
    await admin_session.commit()
    return a, b, other


async def _jobs(db, *devices):
    rollout = uuid4()
    start = datetime.now(timezone.utc)
    jobs = [
        TemplatePushJob(
            tenant_id=device.tenant_id,
            device_id=device.id,
            rollout_id=rollout,
            rendered_content="/system identity set name=example",
            created_at=start + timedelta(milliseconds=index),
        )
        for index, device in enumerate(devices)
    ]
    db.add_all(jobs)
    await db.commit()
    return jobs


async def test_second_rollout_stops_before_touching_a_busy_router(lab, admin_session, monkeypatch):
    a, b, other = lab
    (active,) = await _jobs(admin_session, a)
    busy, later = await _jobs(admin_session, a, b)
    (independent,) = await _jobs(admin_session, other)
    entered = asyncio.Event()
    finish = asyncio.Event()
    contacts = []

    async def contact(job_id):
        contacts.append(job_id)
        if job_id == str(active.id):
            entered.set()
            await finish.wait()
        await template_service._update_job(job_id, status="committed")

    monkeypatch.setattr(template_service, "push_single_device", contact)
    run = template_service._run_push_rollout
    first = asyncio.create_task(run(str(active.rollout_id)))
    try:
        async with asyncio.timeout(10):
            await entered.wait()
            await run(str(busy.rollout_id))
            await run(str(independent.rollout_id))
            assert contacts == [str(active.id), str(independent.id)]
            await admin_session.refresh(busy)
            await admin_session.refresh(later)
            assert busy.status == later.status == "paused"
            assert busy.started_at is None and later.started_at is None
            assert "another template" in busy.error_message.lower()
    finally:
        finish.set()
        await first

    # Use the normal operator Resume action, including its background runner.
    resumed = asyncio.Event()

    async def resume(rollout_id):
        try:
            return await run(rollout_id)
        finally:
            resumed.set()

    monkeypatch.setattr(template_service, "push_to_devices", resume)
    user = CurrentUser(uuid4(), a.tenant_id, "operator")
    result = await control_push(
        a.tenant_id, busy.rollout_id, "resume", current_user=user, db=admin_session
    )
    assert result == {"status": "pending", "count": 2}
    await asyncio.wait_for(resumed.wait(), timeout=10)
    await admin_session.refresh(busy)
    await admin_session.refresh(later)
    assert busy.status == later.status == "committed"
    assert busy.error_message is None
    assert contacts == [str(job.id) for job in (active, independent, busy, later)]


async def test_simultaneous_pushes_only_dispatch_once(lab, admin_session, monkeypatch):
    a, _, _ = lab
    (one,) = await _jobs(admin_session, a)
    (two,) = await _jobs(admin_session, a)
    finish = asyncio.Event()
    contacts = []

    async def contact(job_id):
        contacts.append(job_id)
        if len(contacts) > 1:
            finish.set()
        await finish.wait()
        await template_service._update_job(job_id, status="committed")

    monkeypatch.setattr(template_service, "push_single_device", contact)
    tasks = [
        asyncio.create_task(template_service._run_push_rollout(str(j.rollout_id)))
        for j in (one, two)
    ]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED, timeout=10)
        assert done, "a second rollout must not wait for a device operation"
    finally:
        finish.set()
        await asyncio.gather(*tasks)

    assert len(contacts) == 1
    await admin_session.refresh(one)
    await admin_session.refresh(two)
    assert sorted([one.status, two.status]) == ["committed", "paused"]


async def test_stopped_target_does_not_start_when_the_device_is_free(
    lab, admin_session, monkeypatch
):
    a, _, _ = lab
    (stopped,) = await _jobs(admin_session, a)
    user = CurrentUser(uuid4(), a.tenant_id, "operator")
    await control_push(
        a.tenant_id, stopped.rollout_id, "abort", current_user=user, db=admin_session
    )
    contacts = []

    async def contact(job_id):
        contacts.append(job_id)

    monkeypatch.setattr(template_service, "push_single_device", contact)
    await template_service._run_push_rollout(str(stopped.rollout_id))
    await admin_session.refresh(stopped)
    assert stopped.status == "aborted"
    assert contacts == []


async def test_duplicate_claim_leaves_the_rest_of_the_original_rollout_pending(lab, admin_session):
    a, b, _ = lab
    current, later = await _jobs(admin_session, a, b)
    results = await asyncio.gather(
        template_service._claim_template_push(str(current.id)),
        template_service._claim_template_push(str(current.id)),
    )
    assert sorted(results) == [False, True]
    await admin_session.refresh(current)
    await admin_session.refresh(later)
    assert current.status == "pushing" and later.status == "pending"
    assert current.error_message is None and later.error_message is None


async def test_job_cannot_claim_a_device_in_another_organization(lab, admin_session):
    a, _, other = lab
    (job,) = await _jobs(admin_session, a)
    job.device_id = other.id
    await admin_session.commit()
    assert not await template_service._claim_template_push(str(job.id))
    await admin_session.refresh(job)
    assert job.started_at is None
