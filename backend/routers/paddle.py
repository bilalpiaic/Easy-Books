"""Paddle webhooks (#431). Signature required in production."""
from __future__ import annotations

import json
import os

from fastapi import APIRouter, HTTPException, Request
from sqlmodel import select

from models import BillingEvent, Tenant
from services.paddle_billing import plan_from_event, signature_ok
from services.saas import apply_plan_defaults
from services.security_policy import is_production
from .common import SessionDep

router = APIRouter(prefix="/api/paddle", tags=["paddle"])


def _claim(session, event_id: str) -> bool:
    if not event_id:
        return True
    existing = session.exec(
        select(BillingEvent).where(
            BillingEvent.provider == "paddle",
            BillingEvent.event_id == event_id,
        )
    ).first()
    if existing:
        return False
    session.add(BillingEvent(provider="paddle", event_id=event_id))
    session.commit()
    return True


@router.post("/webhook")
async def paddle_webhook(request: Request, session: SessionDep):
    raw = await request.body()
    secret = (os.environ.get("PADDLE_WEBHOOK_SECRET") or "").strip()
    if secret:
        header = request.headers.get("paddle-signature", "")
        if not signature_ok(secret, raw, header):
            raise HTTPException(400, "Invalid Paddle signature")
    elif is_production():
        raise HTTPException(503, "Paddle webhook secret is not configured")
    try:
        event = json.loads(raw.decode() or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "Invalid JSON") from exc

    event_id = str(event.get("event_id") or event.get("notification_id") or "")
    if not _claim(session, event_id):
        return {"received": True, "duplicate": True}

    etype = event.get("event_type") or event.get("alert_name")
    data = event.get("data") or {}
    custom = data.get("custom_data") or {}
    tenant_id = custom.get("tenant_id")
    plan = plan_from_event(data)
    tenant = None
    if tenant_id:
        try:
            tenant = session.get(Tenant, int(tenant_id))
        except (TypeError, ValueError):
            tenant = None
    if tenant and plan and etype in (
        "subscription.created",
        "subscription.updated",
        "transaction.completed",
    ):
        apply_plan_defaults(tenant, plan)
        tenant.subscription_status = "active"
        tenant.is_suspended = False
        session.add(tenant)
        session.commit()
    elif tenant and etype in ("subscription.canceled", "subscription.cancelled"):
        tenant.is_suspended = True
        tenant.subscription_status = "canceled"
        session.add(tenant)
        session.commit()
    elif tenant and etype == "transaction.payment_failed":
        tenant.subscription_status = "past_due"
        session.add(tenant)
        session.commit()
    return {"received": True}
