"""Serialize named account admissions with changes to billing groups and keys."""

import json
from collections import Counter
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.config import settings
from app.license import LicenseError, verify_license_key
from app.models.user import User

GROUPS = "license_customer_groups"
OWN_ORGS = "license_own_orgs"
KEY = "license_key"
LIMIT = 2


def customer_id(tenant, groups):
    return groups.get(tenant, "").strip().casefold() or tenant


def check_counts(counts, owned, groups):
    totals = Counter()
    for tenant, count in counts:
        if tenant in owned:
            raise HTTPException(
                409,
                "Client IT accounts require a customer organization. Deactivate them before changing ownership.",
            )
        customer = customer_id(tenant, groups)
        totals[customer] += count
        if totals[customer] > LIMIT:
            raise HTTPException(
                409,
                "This customer can have two active Client IT accounts across all sites. Deactivate one first.",
            )
    return totals


def msp_info(raw):
    try:
        info = verify_license_key(raw or "", settings.LICENSE_PUBLIC_KEY)
    except LicenseError:
        return None
    return info if info.tier.startswith("msp_") else None


def require_msp(raw, today):
    info = msp_info(raw)
    if info and date.fromisoformat(info.issued) <= today <= info.updates_until:
        return
    raise HTTPException(409, "An active MSP license is required to enable Client IT accounts.")


async def guard(
    db, *, admission=None, updates=None, inspect_org=None, internal=None, explicit=True
):
    # One transaction lock covers even the first account in an empty group.
    if inspect_org is None:
        await db.execute(text("SELECT pg_advisory_xact_lock(916067, 1)"))
    if updates and not {OWN_ORGS, GROUPS}.intersection(updates):
        return
    values = dict(
        (
            await db.execute(
                text("SELECT key,value FROM system_settings WHERE key = ANY(:keys)"),
                {"keys": [OWN_ORGS, GROUPS, KEY]},
            )
        ).all()
    )
    values.update(updates or {})
    if admission is not None:
        require_msp(values.get(KEY), datetime.now(timezone.utc).date())
    try:
        if values.get(OWN_ORGS) is None:
            owned = {
                await db.scalar(
                    text(
                        "SELECT id FROM tenants WHERE id != :system ORDER BY created_at,id LIMIT 1"
                    ),
                    {"system": UUID(int=0)},
                )
            }
        else:
            owned = {UUID(x) for x in json.loads(values[OWN_ORGS])}
        groups = {
            UUID(k): v for k, v in json.loads(values.get(GROUPS) or "{}").get("groups", {}).items()
        }
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            409, "Review ownership and customer groups before assigning accounts."
        ) from exc
    if inspect_org is not None or internal is not None:
        if (inspect_org or internal) in owned:
            return None
        if not msp_info(values.get(KEY)):
            return None
        if not explicit:
            raise HTTPException(422, "Choose Client IT or internal staff for this customer.")
        if internal is not None:
            raise HTTPException(
                403, "Only a super admin can add internal staff to a managed customer."
            )
    counts = (
        await db.execute(
            select(User.tenant_id, func.count())
            .where(User.client_it, User.is_active)
            .group_by(User.tenant_id)
        )
    ).all()
    if admission is not None:
        counts.append((admission, 1))
    totals = check_counts(counts, owned, groups)
    if inspect_org is not None:
        return {"used": totals[customer_id(inspect_org, groups)], "limit": LIMIT}
