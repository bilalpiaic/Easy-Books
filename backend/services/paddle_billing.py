"""Paddle Merchant of Record checkout + webhooks (#431).

Stripe stays the dormant adapter. When Paddle price ids are set, checkout
uses Paddle. Production with neither rail returns 503 and does not upgrade
the plan. ``TENANT_CARD_PAYMENTS`` stays off: the platform key must not
collect a tenant's customer invoice payments.
"""
from __future__ import annotations

import hashlib
import hmac
import os

_PLANS = ("starter", "pro", "enterprise")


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


def checkout_body(plan: str, tenant_id: int) -> dict:
    token = (os.environ.get("PADDLE_CLIENT_TOKEN") or os.environ.get("PADDLE_API_KEY") or "").strip()
    return {
        "ok": True,
        "mode": "paddle",
        "checkout_url": None,
        "plan": plan,
        "price_id": price_id(plan),
        "client_token": token,
        "custom_data": {"tenant_id": str(tenant_id), "plan": plan},
        "message": "Open Paddle checkout with this price id",
    }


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
