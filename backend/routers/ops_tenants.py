"""Platform-ops tenant entitle API (#370) and pilot provision (#430).

Gated by ``OPS_ADMIN_EMAILS`` (comma-separated, fail-closed when empty).
Tenant ``role=owner`` is not enough — this is Easy-Books staff, not a
customer admin. Entitlements are written on the *target* tenant's audit log.
"""
from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timedelta
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import select

from db import seed_data
from models import Tenant, User, UserInvite
from routers.common import CurrentUserDep, SessionDep, log_audit
from routers.modules import _get_enabled, install_module_for_tenant
from services.entitlements import entitled_ids, is_platform_ops, set_entitled
from services.marketplace.catalog import private_listing_ids, set_private_listings

router = APIRouter(prefix="/api/ops", tags=["ops"])


def require_platform_ops(user: CurrentUserDep) -> User:
    if not is_platform_ops(user.email):
        raise HTTPException(403, "Platform ops only")
    return user


class EntitleBody(BaseModel):
    modules: List[str] = Field(default_factory=list)
    install: bool = False


class PrivateListingsBody(BaseModel):
    extension_ids: List[str] = Field(default_factory=list)


def _tenant_row(session, tenant: Tenant) -> dict:
    owner = session.exec(
        select(User).where(User.tenant_id == tenant.id, User.role == "owner")
    ).first()
    return {
        "id": tenant.id,
        "name": tenant.name,
        "plan": tenant.plan,
        "business_model": tenant.business_model,
        "enabled_modules": _get_enabled(tenant),
        "entitled_modules": entitled_ids(tenant),
        "marketplace_private": sorted(private_listing_ids(tenant)),
        "owner_email": owner.email if owner else None,
    }


@router.get("/tenants")
def list_tenants(
    session: SessionDep,
    user: CurrentUserDep,
    q: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    require_platform_ops(user)
    filters = []
    if q and q.strip():
        filters.append(Tenant.name.ilike(f"%{q.strip()}%"))
    total_n = session.exec(
        select(func.count(Tenant.id)).where(*filters) if filters else select(func.count(Tenant.id))
    ).one()
    query = select(Tenant)
    if filters:
        query = query.where(*filters)
    rows = session.exec(query.order_by(Tenant.id).offset(skip).limit(limit)).all()
    return {"total": int(total_n or 0), "items": [_tenant_row(session, t) for t in rows]}


@router.get("/tenants/{tenant_id}")
def get_tenant(tenant_id: int, session: SessionDep, user: CurrentUserDep):
    require_platform_ops(user)
    tenant = session.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")
    return _tenant_row(session, tenant)


@router.put("/tenants/{tenant_id}/entitled")
def put_entitled(
    tenant_id: int,
    body: EntitleBody,
    session: SessionDep,
    user: CurrentUserDep,
):
    require_platform_ops(user)
    tenant = session.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")

    before = set(entitled_ids(tenant))
    set_entitled(tenant, body.modules)
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    after = set(entitled_ids(tenant))
    added = sorted(after - before)
    removed = sorted(before - after)

    installed: list[dict] = []
    if body.install:
        for mid in sorted(after):
            if mid == "base":
                continue
            result = install_module_for_tenant(
                session, tenant, user, mid, seed_sample=False, check_entitlement=True,
            )
            session.refresh(tenant)
            installed.append({
                "module_id": mid,
                "message": result.get("message"),
                "installed": result.get("installed"),
            })

    action = "ops.revoke" if removed and not added else "ops.entitle"
    log_audit(
        session,
        user,
        action="UPDATE",
        entity_type=action,
        entity_id=tenant.id,
        detail={
            "modules": sorted(after),
            "added": added,
            "removed": removed,
            "install": body.install,
        },
        tenant_id=tenant.id,
    )
    session.commit()
    row = _tenant_row(session, tenant)
    row["added"] = added
    row["removed"] = removed
    row["installed"] = installed
    return row


@router.put("/tenants/{tenant_id}/marketplace-private")
def put_marketplace_private(
    tenant_id: int,
    body: PrivateListingsBody,
    session: SessionDep,
    user: CurrentUserDep,
):
    """Grant private catalog listings (e.g. Weighbridge) to one tenant."""
    require_platform_ops(user)
    tenant = session.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")
    before = private_listing_ids(tenant)
    granted = set_private_listings(tenant, body.extension_ids)
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    after = set(granted)
    log_audit(
        session,
        user,
        action="UPDATE",
        entity_type="ops.marketplace_private",
        entity_id=tenant.id,
        detail={
            "extension_ids": granted,
            "added": sorted(after - before),
            "removed": sorted(before - after),
        },
        tenant_id=tenant.id,
    )
    session.commit()
    return _tenant_row(session, tenant)


class ProvisionBody(BaseModel):
    company_name: str
    owner_email: str
    business_model: str = "simple"
    plan: str = "free"


class CompPlanBody(BaseModel):
    plan: str


class ImportBody(BaseModel):
    company_name: str
    payload: dict[str, Any]
    dry_run: bool = True
    business_model: str = "simple"


@router.post("/tenants", status_code=201)
def provision_tenant(body: ProvisionBody, session: SessionDep, user: CurrentUserDep):
    """Create a tenant plus an owner invite. Email is best-effort; the link is always returned."""
    require_platform_ops(user)
    model = body.business_model if body.business_model in {
        "simple", "services", "trader", "manufacturing", "telecom_franchise",
        "pra_einvoice", "hospital", "yarn_spinning", "textile_processing",
    } else "simple"
    tenant = Tenant(
        name=body.company_name,
        business_model=model,
        enabled_modules=json.dumps(["base"]),
        plan=body.plan if body.plan in ("free", "starter", "pro", "enterprise") else "free",
    )
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    seed_data(tenant.id, session=session)
    token = secrets.token_urlsafe(32)
    invite = UserInvite(
        tenant_id=tenant.id,
        email=body.owner_email.strip().lower(),
        role="owner",
        token=token,
        invited_by_id=user.id,
        expires_at=datetime.utcnow() + timedelta(days=7),
    )
    session.add(invite)
    session.commit()
    origin = os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000").rstrip("/")
    link = f"{origin}/accept-invite?token={token}"
    log_audit(
        session, user, action="CREATE", entity_type="ops.provision",
        entity_id=tenant.id, detail={"owner_email": invite.email}, tenant_id=tenant.id,
    )
    session.commit()
    return {"tenant_id": tenant.id, "invite_url": link, "token": token}


@router.post("/tenants/{tenant_id}/comp-plan")
def comp_plan(tenant_id: int, body: CompPlanBody, session: SessionDep, user: CurrentUserDep):
    require_platform_ops(user)
    tenant = session.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")
    if body.plan not in ("free", "starter", "pro", "enterprise"):
        raise HTTPException(400, "Unknown plan")
    from services.saas import apply_plan_defaults
    apply_plan_defaults(tenant, body.plan)
    tenant.subscription_status = "comp"
    session.add(tenant)
    session.commit()
    log_audit(
        session, user, action="UPDATE", entity_type="ops.comp_plan",
        entity_id=tenant.id, detail={"plan": body.plan}, tenant_id=tenant.id,
    )
    session.commit()
    return _tenant_row(session, tenant)


@router.post("/imports")
def import_company(body: ImportBody, session: SessionDep, user: CurrentUserDep):
    require_platform_ops(user)
    from services.tenant_portability import import_payload
    return import_payload(
        session,
        body.payload,
        company_name=body.company_name,
        dry_run=body.dry_run,
        business_model=body.business_model,
    )


@router.post("/tenants/{tenant_id}/purge")
def purge_tenant(tenant_id: int, session: SessionDep, user: CurrentUserDep):
    require_platform_ops(user)
    from services.tenant_portability import purge_if_due
    return purge_if_due(session, tenant_id)
