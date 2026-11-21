"""Paddle Merchant of Record checkout + webhooks (#431).

Stripe stays the dormant adapter. When Paddle price ids are set, checkout
uses Paddle. Production with neither rail returns 503 and does not upgrade
the plan. ``TENANT_CARD_PAYMENTS`` stays off: the platform key must not
collect a tenant's customer invoice payments.

Entitlements follow the price id Paddle charged and the server-issued
checkout row. ``custom_data.plan`` and ``custom_data.tenant_id`` are ignored:
Paddle signs them, but the browser chooses them.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from sqlmodel import select

from models import PaddleCheckout, Tenant, utc_now
from services.saas import apply_plan_defaults

_PLANS = ("starter", "pro", "enterprise")
_CHECKOUT_TTL = timedelta(hours=24)
_GRANT_EVENTS = frozenset({
    "subscription.created",
    "subscription.updated",
    "transaction.completed",
})
_CANCEL_EVENTS = frozenset({"subscription.canceled", "subscription.cancelled"})


def tenant_card_payments_enabled() -> bool:
    return (os.environ.get("TENANT_CARD_PAYMENTS") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def price_id(plan: str) -> str:
    return (os.environ.get(f"PADDLE_PRICE_{plan.upper()}") or "").strip()


def paddle_configured() -> bool:
    if not (os.environ.get("PADDLE_CLIENT_TOKEN") or os.environ.get("PADDLE_API_KEY") or "").strip():
        return False
    return any(price_id(plan) for plan in _PLANS)


def paddle_environment() -> str:
    explicit = (os.environ.get("PADDLE_ENV") or "").strip().lower()
    if explicit in ("sandbox", "production"):
        return explicit
    token = (os.environ.get("PADDLE_CLIENT_TOKEN") or os.environ.get("PADDLE_API_KEY") or "").strip()
    if token.startswith("test_"):
        return "sandbox"
    return "production"


def checkout_body(plan: str, checkout_ref: str) -> dict:
    token = (os.environ.get("PADDLE_CLIENT_TOKEN") or os.environ.get("PADDLE_API_KEY") or "").strip()
    environment = paddle_environment()
    return {
        "ok": True,
        "mode": "paddle",
        "environment": environment,
        "checkout_url": None,
        "plan": plan,
        "price_id": price_id(plan),
        "client_token": token,
        "custom_data": {"checkout_ref": checkout_ref},
        "message": f"Open Paddle {environment} checkout with this price id",
    }


def start_checkout(session, plan: str, tenant_id: int) -> dict:
    """Persist a one-day checkout and return the overlay payload."""
    ref = secrets.token_urlsafe(32)
    session.add(PaddleCheckout(
        checkout_ref=ref,
        tenant_id=tenant_id,
        plan=plan,
        price_id=price_id(plan),
        status="pending",
        expires_at=utc_now() + _CHECKOUT_TTL,
    ))
    session.commit()
    return checkout_body(plan, ref)


def _price_index() -> tuple[dict[str, str], set[str]]:
    """Map a configured price id to one plan. Shared ids grant nothing."""
    by_price: dict[str, str] = {}
    ambiguous: set[str] = set()
    for plan in _PLANS:
        pid = price_id(plan)
        if not pid:
            continue
        if pid in by_price:
            ambiguous.add(pid)
        by_price[pid] = plan
    return by_price, ambiguous


def _item_price_id(item) -> str:
    if not isinstance(item, dict):
        return ""
    price = item.get("price")
    if isinstance(price, dict):
        return str(price.get("id") or "").strip()
    if isinstance(price, str):
        return price.strip()
    return str(item.get("price_id") or "").strip()


def paid_plan(data: dict) -> str | None:
    """The single plan whose configured price id was charged.

    Client ``custom_data.plan`` is never read. A price id configured for more
    than one plan is ignored. The event grants nothing unless the remaining
    ids all name the same plan.
    """
    if not isinstance(data, dict):
        return None
    by_price, ambiguous = _price_index()
    items = data.get("items") or []
    if not isinstance(items, list):
        return None
    found: set[str] = set()
    for item in items:
        pid = _item_price_id(item)
        if not pid or pid in ambiguous:
            continue
        plan = by_price.get(pid)
        if plan:
            found.add(plan)
    if len(found) != 1:
        return None
    return found.pop()


def checkout_ref_from(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    custom = data.get("custom_data")
    if not isinstance(custom, dict):
        return ""
    return str(custom.get("checkout_ref") or "").strip()


def subscription_id_from(data: dict, etype: str) -> str:
    if not isinstance(data, dict):
        return ""
    explicit = str(data.get("subscription_id") or "").strip()
    if explicit:
        return explicit
    if (etype or "").startswith("subscription."):
        return str(data.get("id") or "").strip()
    return ""


def _as_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _expired(row: PaddleCheckout) -> bool:
    return _as_aware(row.expires_at) <= utc_now()


def _by_ref(session, ref: str) -> PaddleCheckout | None:
    if not ref:
        return None
    return session.exec(
        select(PaddleCheckout).where(PaddleCheckout.checkout_ref == ref)
    ).first()


def _by_subscription(session, sub_id: str) -> PaddleCheckout | None:
    if not sub_id:
        return None
    return session.exec(
        select(PaddleCheckout).where(PaddleCheckout.paddle_subscription_id == sub_id)
    ).first()


def _activate(session, tenant_id: int, plan: str) -> bool:
    tenant = session.get(Tenant, tenant_id)
    if not tenant:
        return False
    apply_plan_defaults(tenant, plan)
    tenant.subscription_status = "active"
    tenant.is_suspended = False
    session.add(tenant)
    return True


def apply_paddle_notification(session, event: dict) -> dict:
    """Grant, suspend, or mark past_due. Returns ``{"applied": bool}``.

    A pending checkout is fulfilled once, and only when the paid price id is
    the one that checkout was issued for. The tenant comes from that row.
    Later plan changes, cancellation, and payment failure follow the
    subscription id stored on that fulfillment — not ``custom_data``.
    """
    etype = str(event.get("event_type") or event.get("alert_name") or "")
    data = event.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    sub_id = subscription_id_from(data, etype)
    linked = _by_subscription(session, sub_id)
    plan = paid_plan(data)

    if etype in _GRANT_EVENTS:
        if linked and plan:
            if not _activate(session, linked.tenant_id, plan):
                return {"applied": False}
            linked.plan = plan
            linked.price_id = price_id(plan)
            linked.status = "fulfilled"
            session.add(linked)
            session.commit()
            return {"applied": True}

        checkout = _by_ref(session, checkout_ref_from(data))
        if checkout is None or checkout.status != "pending" or _expired(checkout):
            return {"applied": False}
        if plan is None or plan != checkout.plan or price_id(plan) != checkout.price_id:
            return {"applied": False}
        if sub_id and _by_subscription(session, sub_id) not in (None, checkout):
            return {"applied": False}
        if not _activate(session, checkout.tenant_id, plan):
            return {"applied": False}
        if sub_id:
            checkout.paddle_subscription_id = sub_id
        checkout.status = "fulfilled"
        session.add(checkout)
        session.commit()
        return {"applied": True}

    if etype in _CANCEL_EVENTS or etype == "transaction.payment_failed":
        if linked is None:
            return {"applied": False}
        tenant = session.get(Tenant, linked.tenant_id)
        if tenant is None:
            return {"applied": False}
        if etype in _CANCEL_EVENTS:
            tenant.is_suspended = True
            tenant.subscription_status = "canceled"
            linked.status = "canceled"
        else:
            tenant.subscription_status = "past_due"
        session.add(tenant)
        session.add(linked)
        session.commit()
        return {"applied": True}

    return {"applied": False}


def signature_ok(secret: str, raw: bytes, header: str) -> bool:
    """Paddle-Signature: ts=unix;h1=hex."""
    parts = {}
    for piece in (header or "").split(";"):
        if "=" in piece:
            key, value = piece.split("=", 1)
            parts[key.strip()] = value.strip()
    ts = parts.get("ts")
    sent = parts.get("h1")
    if not ts or not sent:
        return False
    signed = hmac.new(secret.encode(), f"{ts}:".encode() + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signed, sent)
