"""Paddle webhooks (#431). Signature required in production."""
from __future__ import annotations

import json
import os

from fastapi import APIRouter, HTTPException, Request
from sqlmodel import select

from models import BillingEvent
from services.paddle_billing import apply_paddle_notification, signature_ok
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

    result = apply_paddle_notification(session, event)
    return {"received": True, **result}
