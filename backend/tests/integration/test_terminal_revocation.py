"""A successful revocation must already be visible to other API workers."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import set_tenant_context
from app.middleware.tenant_context import CurrentUser
from app.models import AuditLog
from app.routers.terminal_keys import revoke
from app.services import terminal_keys as keys

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("commit_fails", [False, True])
async def test_revocation_commit_boundary(
    app_engine, admin_session, auth_headers_factory, tmp_path, monkeypatch, commit_fails
):
    auth = await auth_headers_factory(admin_session, role="viewer")
    tenant = UUID(auth["tenant_id"])
    user = CurrentUser(UUID(auth["user_id"]), tenant, "viewer")
    kid = uuid4()
    fingerprint = "SHA256:" + "A" * 43
    monkeypatch.setattr(keys, "ROOT", tmp_path)
    files = (keys.public_path(fingerprint), tmp_path / str(kid))
    for path in files:
        path.touch()
    await admin_session.execute(
        text("""INSERT INTO terminal_keys (id, tenant_id, user_id, name, fingerprint, token_hash)
                VALUES (:id, :tenant, :user, 'fixture', :fp, 'fixture')"""),
        {"id": kid, "tenant": tenant, "user": user.user_id, "fp": fingerprint},
    )
    await admin_session.commit()

    async with AsyncSession(app_engine) as db:
        await set_tenant_context(db, str(tenant))

        async def fail_commit():
            await db.flush()
            raise RuntimeError("simulated commit failure")

        if commit_fails:
            monkeypatch.setattr(db, "commit", fail_commit)
            with pytest.raises(RuntimeError, match="simulated commit failure"):
                await revoke(tenant, kid, user, db)
            await db.rollback()
        else:
            await revoke(tenant, kid, user, db)

        # Read from an independent connection before request cleanup can commit.
        remaining = await admin_session.scalar(
            text("SELECT count(*) FROM terminal_keys WHERE id=:id"), {"id": kid}
        )
        audit = await admin_session.scalar(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant,
                AuditLog.user_id == user.user_id,
                AuditLog.action == "terminal_revoke",
                AuditLog.resource_type == "terminal_key",
                AuditLog.resource_id == str(kid),
            )
        )
        if commit_fails:
            assert remaining == 1
            assert audit is None
            assert all(path.exists() for path in files)
        else:
            assert remaining == 0
            assert audit is not None
            assert not any(path.exists() for path in files)
