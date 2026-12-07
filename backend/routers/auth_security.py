"""TOTP 2FA + OAuth SSO helpers attached to auth router (#118)."""
from __future__ import annotations

import os
import uuid
from datetime import timedelta
from typing import Optional
from urllib.parse import urlencode

import httpx
import pyotp
from fastapi import APIRouter, HTTPException, Request, Response
from jose import JWTError, jwt
from pydantic import BaseModel
from sqlmodel import select

from auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    ALGORITHM,
    SECRET_KEY,
    create_access_token,
)
from models import Tenant, User, utc_now
from services.crypto_secrets import decrypt_secret, encrypt_secret
from services.security_policy import demo_login_allowed, owner_must_setup_totp, owner_totp_locked
from services.standalone_trial import trial_info

from .common import CurrentUserDep, SessionDep
from .auth import (
    _set_access_cookie,
    _set_csrf_cookie,
    router as auth_router,
)
import secrets as _secrets
import json as _json

# Mounted via include in auth — we add routes onto the same auth_router.


class TotpCode(BaseModel):
    code: str


class TotpVerify(BaseModel):
    partial_token: str
    code: str


def _totp_code(raw: str) -> str:
    """Microsoft Authenticator (and others) may insert a space: ``123 456``."""
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def _plain_totp_secret(stored: str) -> str:
    try:
        return decrypt_secret(stored)
    except ValueError as exc:
        raise HTTPException(
            400,
            "Authenticator secret could not be read. Click Set up 2FA again.",
        ) from exc


def _issue_full_token(user: User, response: Response) -> dict:
    token = create_access_token(
        data={
            "sub": user.email,
            "tenant_id": user.tenant_id,
            "full_name": user.full_name,
            "role": user.role,
            "jti": str(uuid.uuid4()),
        },
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    _set_access_cookie(response, token)
    csrf = _secrets.token_urlsafe(32)
    _set_csrf_cookie(response, csrf)
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": user.role,
        "csrf_token": csrf,
        "must_change_password": user.must_change_password,
        "onboarding_required": False,
        "addons_suggested": False,
        "totp_enabled": bool(getattr(user, "totp_enabled", False)),
        "totp_setup_required": owner_must_setup_totp(user),
    }


@auth_router.post("/totp/setup")
def totp_setup(session: SessionDep, user: CurrentUserDep):
    secret = pyotp.random_base32()
    user.totp_secret = encrypt_secret(secret)
    user.totp_enabled = False
    session.add(user)
    session.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="Easy-Books")
    return {"secret": secret, "otpauth_url": uri}


@auth_router.post("/totp/enable")
def totp_enable(body: TotpCode, session: SessionDep, user: CurrentUserDep):
    if not user.totp_secret:
        raise HTTPException(400, "Call /totp/setup first")
    plain = _plain_totp_secret(user.totp_secret)
    if not pyotp.TOTP(plain).verify(_totp_code(body.code), valid_window=1):
        raise HTTPException(401, "Invalid OTP code")
    user.totp_enabled = True
    user.totp_verified_at = utc_now()
    session.add(user)
    session.commit()
    return {"ok": True, "totp_enabled": True}


@auth_router.post("/totp/disable")
def totp_disable(body: TotpCode, session: SessionDep, user: CurrentUserDep):
    if owner_totp_locked(user):
        raise HTTPException(
            400,
            "Owners must keep authenticator 2FA enabled on this server.",
        )
    if not user.totp_enabled or not user.totp_secret:
        user.totp_enabled = False
        user.totp_secret = None
        session.add(user)
        session.commit()
        return {"ok": True}
    plain = _plain_totp_secret(user.totp_secret)
    if not pyotp.TOTP(plain).verify(_totp_code(body.code), valid_window=1):
        raise HTTPException(401, "Invalid OTP code")
    user.totp_enabled = False
    user.totp_secret = None
    user.totp_verified_at = None
    session.add(user)
    session.commit()
    return {"ok": True, "totp_enabled": False}


@auth_router.post("/totp/verify")
def totp_verify(body: TotpVerify, session: SessionDep, response: Response):
    try:
        payload = jwt.decode(body.partial_token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(401, "Invalid or expired partial token")
    if not payload.get("totp_pending"):
        raise HTTPException(401, "Not a TOTP pending token")
    email = payload.get("sub")
    user = session.exec(select(User).where(User.email == email)).first()
    if not user or not user.totp_enabled or not user.totp_secret:
        raise HTTPException(401, "2FA not enabled for this user")
    plain = _plain_totp_secret(user.totp_secret)
    if not pyotp.TOTP(plain).verify(_totp_code(body.code), valid_window=1):
        raise HTTPException(401, "Invalid OTP code")
    user.last_login_at = utc_now()
    session.add(user)
    session.commit()
    return _issue_full_token(user, response)


def _microsoft_allowed_tenants() -> set[str]:
    """Entra tenant IDs permitted for Microsoft SSO.

    Microsoft SSO stays off unless MICROSOFT_TENANT_ID and/or
    MICROSOFT_ALLOWED_TENANTS is configured — /common/ alone is unsafe
    because any Entra tenant can assert arbitrary email claims (#C3).
    """
    raw = []
    single = os.environ.get("MICROSOFT_TENANT_ID", "").strip()
    if single:
        raw.append(single)
    multi = os.environ.get("MICROSOFT_ALLOWED_TENANTS", "").strip()
    if multi:
        raw.extend(p.strip() for p in multi.split(",") if p.strip())
    return {t.lower() for t in raw}


def _microsoft_sso_enabled() -> bool:
    return bool(
        os.environ.get("MICROSOFT_CLIENT_ID", "").strip()
        and os.environ.get("MICROSOFT_CLIENT_SECRET", "").strip()
        and _microsoft_allowed_tenants()
    )


def _microsoft_authority() -> str:
    """Prefer a single-tenant authority when only one tid is configured."""
    allowed = _microsoft_allowed_tenants()
    single = os.environ.get("MICROSOFT_TENANT_ID", "").strip()
    if single:
        return f"https://login.microsoftonline.com/{single}"
    if len(allowed) == 1:
        return f"https://login.microsoftonline.com/{next(iter(allowed))}"
    return "https://login.microsoftonline.com/common"


def _unverified_jwt_claims(token: str) -> dict:
    """Decode a JWT payload without signature verification (claim extraction)."""
    import base64

    try:
        parts = token.split(".")
        if len(parts) < 2:
            return {}
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        return _json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
    except Exception:
        return {}


@auth_router.get("/oauth/providers")
def oauth_providers():
    return {
        "google": bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET")),
        # Microsoft requires an allowlisted Entra tenant — credentials alone
        # are not enough (blocks email-claim takeover via foreign tenants).
        "microsoft": _microsoft_sso_enabled(),
        "demo_login": demo_login_allowed(),
        "demo_trial": trial_info(),
    }


def _oauth_redirect_base() -> str:
    return os.environ.get(
        "OAUTH_REDIRECT_BASE",
        os.environ.get("FRONTEND_ORIGIN", "http://localhost:8000"),
    ).rstrip("/")


@auth_router.get("/oauth/google")
def oauth_google_start():
    cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    if not cid:
        raise HTTPException(503, "Google OAuth not configured")
    params = urlencode({
        "client_id": cid,
        "redirect_uri": f"{_oauth_redirect_base()}/api/auth/oauth/google/callback",
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "online",
        "prompt": "select_account",
    })
    from fastapi.responses import RedirectResponse
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")


@auth_router.get("/oauth/google/callback")
def oauth_google_callback(
    session: SessionDep, response: Response, code: Optional[str] = None
):
    if not code:
        raise HTTPException(400, "Missing code")
    token_resp = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "redirect_uri": f"{_oauth_redirect_base()}/api/auth/oauth/google/callback",
            "grant_type": "authorization_code",
        },
        timeout=15.0,
    )
    token_resp.raise_for_status()
    tokens = token_resp.json()
    access = tokens.get("access_token")
    id_claims = _unverified_jwt_claims(tokens.get("id_token") or "")
    info = httpx.get(
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {access}"},
        timeout=15.0,
    )
    info.raise_for_status()
    profile = info.json()
    sub = id_claims.get("sub") or profile.get("id")
    email = profile.get("email")
    # Google marks verified emails; refuse unverified claims.
    verified = profile.get("verified_email")
    if verified is None:
        verified = id_claims.get("email_verified")
    if email and verified is False:
        raise HTTPException(403, "Google email is not verified")
    return _finish_oauth(
        session, response, "google", sub, email, profile.get("name"),
        email_verified=bool(verified) if verified is not None else True,
    )


@auth_router.get("/oauth/microsoft")
def oauth_microsoft_start():
    if not _microsoft_sso_enabled():
        raise HTTPException(
            503,
            "Microsoft OAuth not configured (set MICROSOFT_CLIENT_ID/SECRET and "
            "MICROSOFT_TENANT_ID or MICROSOFT_ALLOWED_TENANTS)",
        )
    cid = os.environ.get("MICROSOFT_CLIENT_ID", "").strip()
    params = urlencode({
        "client_id": cid,
        "response_type": "code",
        "redirect_uri": f"{_oauth_redirect_base()}/api/auth/oauth/microsoft/callback",
        "response_mode": "query",
        "scope": "openid email profile User.Read",
    })
    from fastapi.responses import RedirectResponse
    return RedirectResponse(f"{_microsoft_authority()}/oauth2/v2.0/authorize?{params}")


@auth_router.get("/oauth/microsoft/callback")
def oauth_microsoft_callback(
    session: SessionDep, response: Response, code: Optional[str] = None
):
    if not _microsoft_sso_enabled():
        raise HTTPException(503, "Microsoft OAuth not configured")
    if not code:
        raise HTTPException(400, "Missing code")
    token_resp = httpx.post(
        f"{_microsoft_authority()}/oauth2/v2.0/token",
        data={
            "code": code,
            "client_id": os.environ["MICROSOFT_CLIENT_ID"],
            "client_secret": os.environ["MICROSOFT_CLIENT_SECRET"],
            "redirect_uri": f"{_oauth_redirect_base()}/api/auth/oauth/microsoft/callback",
            "grant_type": "authorization_code",
        },
        timeout=15.0,
    )
    token_resp.raise_for_status()
    tokens = token_resp.json()
    access = tokens.get("access_token")
    id_claims = _unverified_jwt_claims(tokens.get("id_token") or "")
    # Prefer immutable oid+tid from the ID token; fall back to access token.
    if not id_claims.get("oid") or not id_claims.get("tid"):
        id_claims = {**_unverified_jwt_claims(access or ""), **id_claims}
    tid = str(id_claims.get("tid") or "").lower()
    oid = str(id_claims.get("oid") or "").strip()
    if not tid or not oid:
        raise HTTPException(400, "Microsoft token missing oid/tid claims")
    allowed = _microsoft_allowed_tenants()
    if tid not in allowed:
        raise HTTPException(403, "Microsoft tenant is not allowlisted for SSO")

    info = httpx.get(
        "https://graph.microsoft.com/v1.0/me",
        headers={"Authorization": f"Bearer {access}"},
        timeout=15.0,
    )
    info.raise_for_status()
    profile = info.json()
    email = (
        id_claims.get("email")
        or id_claims.get("preferred_username")
        or profile.get("mail")
        or profile.get("userPrincipalName")
    )
    # Immutable identity key: tid:oid (never email alone).
    sub = f"{tid}:{oid}"
    return _finish_oauth(
        session, response, "microsoft", sub, email, profile.get("displayName"),
        email_verified=True,  # Entra sign-in implies org-verified identity
    )


def _finish_oauth(
    session,
    response,
    provider,
    sub,
    email,
    full_name,
    *,
    email_verified: bool = False,
):
    from fastapi.responses import RedirectResponse
    from auth import get_password_hash

    if not sub:
        raise HTTPException(400, "OAuth provider did not return a stable subject id")
    if not email:
        raise HTTPException(400, "OAuth provider did not return an email")
    email = str(email).strip().lower()
    sub = str(sub)

    # 1) Prefer immutable provider subject — never email alone (#C3).
    user = session.exec(
        select(User).where(
            User.oauth_provider == provider,
            User.oauth_sub == sub,
        )
    ).first()

    if user is None:
        existing = session.exec(select(User).where(User.email == email)).first()
        if existing:
            # Refuse auto-link: an attacker who controls an email claim must
            # not inherit an existing local account. Link SSO from a logged-in
            # session (future) or have an admin provision the binding.
            raise HTTPException(
                403,
                "An account with this email already exists. Sign in with your "
                "password, then link SSO from account settings — automatic "
                "linking by email is disabled.",
            )
        if os.environ.get("ALLOW_SSO_SIGNUP", "false").lower() != "true":
            raise HTTPException(403, "No account for this email; SSO signup disabled")
        if not email_verified:
            raise HTTPException(403, "SSO email is not verified")
        from services.signup_policy import signup_denied_detail
        denied = signup_denied_detail(session, email)
        if denied:
            raise HTTPException(403, denied)
        tenant = Tenant(name=f"{full_name or email}'s Company")
        session.add(tenant)
        session.commit()
        session.refresh(tenant)
        from db import seed_data
        seed_data(tenant.id, session=session)
        user = User(
            email=email,
            hashed_password=get_password_hash(_secrets.token_urlsafe(24)),
            full_name=full_name,
            tenant_id=tenant.id,
            role="owner",
            oauth_provider=provider,
            oauth_sub=sub,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
    else:
        # Bound identity — refresh login stamp; do not rebind by email.
        if user.email.lower() != email and email_verified:
            # Keep email in sync only for already-linked identities.
            clash = session.exec(select(User).where(User.email == email)).first()
            if clash is None or clash.id == user.id:
                user.email = email
        user.last_login_at = utc_now()
        session.add(user)
        session.commit()

    if user.totp_enabled:
        # Still require TOTP after SSO
        partial = create_access_token(
            data={"sub": user.email, "tenant_id": user.tenant_id, "totp_pending": True},
            expires_delta=timedelta(minutes=5),
        )
        front = os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000").rstrip("/")
        return RedirectResponse(f"{front}/login?totp=1&partial={partial}")

    result = _issue_full_token(user, response)
    front = os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000").rstrip("/")
    # Pass token via fragment for SPA to pick up (cookie also set)
    return RedirectResponse(f"{front}/login?sso=1&token={result['access_token']}")
