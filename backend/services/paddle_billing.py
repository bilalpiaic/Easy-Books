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


def paddle_environment() -> str:
    explicit = (os.environ.get("PADDLE_ENV") or "").strip().lower()
    if explicit in ("sandbox", "production"):
        return explicit
    token = (os.environ.get("PADDLE_CLIENT_TOKEN") or os.environ.get("PADDLE_API_KEY") or "").strip()
    if token.startswith("test_"):
        return "sandbox"
    return "production"


def checkout_body(plan: str, tenant_id: int) -> dict:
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
        "custom_data": {"tenant_id": str(tenant_id), "plan": plan},
        "message": f"Open Paddle {environment} checkout with this price id",
    }


def plan_from_event(data: dict) -> str | None:
    """Plan name from checkout custom_data, else the configured price id."""
    custom = data.get("custom_data") or {}
    named = str(custom.get("plan") or "").strip().lower()
    if named in _PLANS:
        return named
    by_price = {price_id(plan): plan for plan in _PLANS if price_id(plan)}
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        price = item.get("price")
        pid = ""
        if isinstance(price, dict):
            pid = str(price.get("id") or "")
        elif isinstance(price, str):
            pid = price
        if pid in by_price:
            return by_price[pid]
    return None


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
