"""Public signup gates (#430 invite-only, #432 open-signup preflight).

Unset ``SIGNUP_ENABLED`` is on in dev/test and off in production. Turning it
on in production requires Turnstile/hCaptcha, email verification, SMTP, and a
disposable-domain block. SSO signup uses the same gate.

CAPTCHA verification is delegated to ``services.bot_protection`` so login /
forgot-password can share the same provider wiring.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlmodel import Session, func, select

from models import User
from services.bot_protection import (
    captcha_secret,
    captcha_site_key,
    enforce_captcha,
    verify_captcha,
)
from services.security_policy import is_production

_DISPOSABLE = {
    "mailinator.com",
    "guerrillamail.com",
    "yopmail.com",
    "10minutemail.com",
    "tempmail.com",
    "trashmail.com",
}


def _flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def signup_enabled() -> bool:
    raw = (os.environ.get("SIGNUP_ENABLED") or "").strip()
    if not raw:
        return not is_production()
    return raw.lower() in ("1", "true", "yes", "on")


def signup_preflight_gaps() -> list[str]:
    """Missing controls that must exist before production signup is allowed.

    CAPTCHA requires both secret **and** site key — secret-only env used to
    pass preflight while ``captcha_required_for`` no-oped, leaving signup
    open without a bot gate.
    """
    if not is_production():
        return []
    gaps: list[str] = []
    if not captcha_secret() or not captcha_site_key():
        gaps.append("Turnstile/hCaptcha")
    if not _flag("SIGNUP_EMAIL_VERIFICATION"):
        gaps.append("email verification")
    if not (os.environ.get("SMTP_HOST") or "").strip():
        gaps.append("SMTP")
    if not _flag("SIGNUP_BLOCK_DISPOSABLE"):
        gaps.append("disposable-domain block")
    return gaps


def signup_denied_detail(session: Session, email: str, turnstile_token: str | None = None) -> str | None:
    if not signup_enabled():
        return "Public signup is disabled"
    gaps = signup_preflight_gaps()
    if gaps:
        return "Signup preflight refused: " + ", ".join(gaps)
    allow = {
        part.strip().lower()
        for part in (os.environ.get("SIGNUP_ALLOWLIST") or "").split(",")
        if part.strip()
    }
    if allow and email.strip().lower() not in allow:
        return "This email is not on the signup allowlist"
    if _flag("SIGNUP_BLOCK_DISPOSABLE"):
        domain = email.split("@")[-1].strip().lower()
        if domain in _DISPOSABLE:
            return "Disposable email domains are not accepted"
    cap_raw = (os.environ.get("SIGNUP_DAILY_CAP") or "").strip()
    if cap_raw:
        cap = int(cap_raw)
        start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        n = session.exec(
            select(func.count(User.id)).where(User.created_at >= start)
        ).one()
        if int(n or 0) >= cap:
            return "Daily signup cap reached"
    denied = enforce_captcha("signup", turnstile_token, session=session)
    if denied:
        return denied
    return None


def verify_turnstile(secret: str, token: str) -> bool:
    """Back-compat wrapper — prefers the shared bot_protection verifier."""
    if not token:
        return False
    # If caller passed an explicit secret, temporarily honour TURNSTILE_SECRET
    # semantics via verify_captcha when env matches; otherwise do a one-shot.
    if (os.environ.get("TURNSTILE_SECRET") or "").strip() == secret:
        return verify_captcha(token)
    import json
    import urllib.request
    body = json.dumps({"secret": secret, "response": token}).encode()
    req = urllib.request.Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode())
    except Exception:
        return False
    return bool(payload.get("success"))
