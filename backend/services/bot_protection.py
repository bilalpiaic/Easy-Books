"""Optional CAPTCHA for signup / login / forgot-password.

Providers (Turnstile or hCaptcha) activate only when both site key and secret
are set — desktop and self-hosted installs keep working with zero config.

Progressive challenges: after ``CAPTCHA_AFTER_FAILURES`` recent login failures
from an IP (default 3), login and forgot-password require a CAPTCHA even when
``CAPTCHA_ALWAYS`` is off. Signup always requires CAPTCHA when a provider is
configured (spam gate).
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session, func, select

from models import LoginAttempt
from services.security_log import security_event


def _flag(name: str, default: str = "false") -> bool:
    return (os.environ.get(name) or default).strip().lower() in ("1", "true", "yes", "on")


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def captcha_provider() -> str | None:
    """Return ``turnstile``, ``hcaptcha``, or ``None`` when unset."""
    if _env("TURNSTILE_SITE_KEY") and _env("TURNSTILE_SECRET"):
        return "turnstile"
    if _env("HCAPTCHA_SITE_KEY") and _env("HCAPTCHA_SECRET"):
        return "hcaptcha"
    # Legacy: secret-only Turnstile (signup_policy already supported this).
    if _env("TURNSTILE_SECRET"):
        return "turnstile"
    return None


def captcha_site_key() -> str | None:
    provider = captcha_provider()
    if provider == "turnstile":
        return _env("TURNSTILE_SITE_KEY") or None
    if provider == "hcaptcha":
        return _env("HCAPTCHA_SITE_KEY") or None
    return None


def captcha_secret() -> str | None:
    provider = captcha_provider()
    if provider == "turnstile":
        return _env("TURNSTILE_SECRET") or None
    if provider == "hcaptcha":
        return _env("HCAPTCHA_SECRET") or None
    return None


def captcha_after_failures() -> int:
    raw = _env("CAPTCHA_AFTER_FAILURES") or "3"
    try:
        return max(0, int(raw))
    except ValueError:
        return 3


def public_config(
    *,
    session: Session | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """Public CAPTCHA config for the auth UI.

    When ``session`` + ``ip`` are supplied, ``required_now`` reflects whether
    the progressive gate is already tripped for that client — so login /
    forgot-password can mount the widget *before* the next POST fails.
    """
    provider = captcha_provider()
    site_key = captcha_site_key() if provider else None
    configured = bool(provider and captcha_secret() and site_key)
    return {
        "captcha": {
            "provider": provider if site_key else None,
            "site_key": site_key,
            "always": _flag("CAPTCHA_ALWAYS"),
            "after_failures": captcha_after_failures(),
            "required_on_signup": configured,
            "required_now": (
                captcha_required_for("login", session=session, ip=ip)
                if configured and session is not None and ip
                else False
            ),
        }
    }


def verify_captcha(token: str | None, *, remoteip: str | None = None) -> bool:
    """Server-side verify. Returns False on missing token / network / reject."""
    provider = captcha_provider()
    secret = captcha_secret()
    if not provider or not secret:
        return True  # not configured → pass
    if not (token or "").strip():
        return False
    try:
        if provider == "turnstile":
            body = json.dumps({
                "secret": secret,
                "response": token.strip(),
                **({"remoteip": remoteip} if remoteip else {}),
            }).encode()
            req = urllib.request.Request(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        else:
            form = {"secret": secret, "response": token.strip()}
            if remoteip:
                form["remoteip"] = remoteip
            data = urllib.parse.urlencode(form).encode()
            req = urllib.request.Request(
                "https://hcaptcha.com/siteverify",
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode())
        return bool(payload.get("success"))
    except Exception:
        return False


def recent_login_failures(session: Session, ip: str) -> int:
    """Count recent *failed* login attempts for progressive CAPTCHA.

    Successful logins (``failed=False``) are excluded so shared NAT traffic
    does not permanently trip the bot gate for everyone on that IP.
    """
    window = int(_env("CAPTCHA_FAILURE_WINDOW_SEC") or "900")  # 15 min
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=window)
    return int(
        session.exec(
            select(func.count(LoginAttempt.id)).where(
                LoginAttempt.ip == ip,
                LoginAttempt.failed == True,  # noqa: E712
                LoginAttempt.attempted_at >= cutoff,
            )
        ).one()
        or 0
    )


def captcha_required_for(
    surface: str,
    *,
    session: Session | None = None,
    ip: str | None = None,
) -> bool:
    """Whether this surface must present a CAPTCHA right now.

    ``surface``: signup | login | forgot_password

    Requires a public site key as well as a secret — otherwise the UI cannot
    render a widget and progressive enforcement would soft-lock the IP.
    """
    if not captcha_provider() or not captcha_secret() or not captcha_site_key():
        return False
    if surface == "signup":
        return True
    if _flag("CAPTCHA_ALWAYS"):
        return True
    threshold = captcha_after_failures()
    if threshold <= 0 or session is None or not ip:
        return False
    return recent_login_failures(session, ip) >= threshold


def enforce_captcha(
    surface: str,
    token: str | None,
    *,
    session: Session | None = None,
    ip: str | None = None,
) -> str | None:
    """Return an error detail string if the CAPTCHA check fails, else None."""
    if not captcha_required_for(surface, session=session, ip=ip):
        # Soft path: if a token is supplied while configured, still verify it
        # so a broken widget fails closed rather than silently ignored.
        if token and captcha_secret() and not verify_captcha(token, remoteip=ip):
            security_event("captcha_failed", surface=surface, ip=ip, reason="invalid_token")
            return "CAPTCHA verification failed"
        return None
    if not verify_captcha(token, remoteip=ip):
        security_event(
            "captcha_required_or_failed",
            surface=surface,
            ip=ip,
            had_token=bool(token),
        )
        return "CAPTCHA verification failed"
    return None
