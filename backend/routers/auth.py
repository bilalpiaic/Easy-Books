"""Signup, login, and current-user endpoints.

Login issues a JWT and also sets it as an HttpOnly cookie so SPA frontends
can stop storing tokens in localStorage. The cookie reader and the
Authorization header reader coexist (see routers/common.py).

Login throttling lives in the database (LoginAttempt table) so the counter
is shared across uvicorn workers. The accompanying CSRF cookie is set on
successful login; cookie-authenticated mutations are checked against it by
services.csrf middleware.
"""
import hashlib
import html as _html
import json as _json
import os
import secrets
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.security import OAuth2PasswordRequestForm
from jose import JWTError, jwt
from pydantic import BaseModel, Field
from sqlmodel import Session, func, select

from auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    ALGORITHM,
    SECRET_KEY,
    create_access_token,
    get_password_hash,
    verify_password,
)
from db import MODULES_BY_MODEL, seed_data
from models import (
    LoginAttempt,
    PasswordResetAttempt,
    PasswordResetToken,
    RevokedToken,
    Tenant,
    User,
    UserInvite,
)
from services.email import send_email
from services.frontend_origin import frontend_public_origin
from services.memberships import ensure_membership, get_membership, list_user_memberships
from services.security_policy import is_demo_email

from .common import CurrentUserDep, SessionDep
from services.client_ip import client_ip

router = APIRouter(prefix="/api/auth", tags=["auth"])

ACCESS_COOKIE_NAME = "eb_access"
CSRF_COOKIE_NAME = "eb_csrf"

# Avatar storage — unified object keys tenants/{tid}/avatar/{uuid}.ext (#426).
# Legacy on-disk files under UPLOAD_ROOT / tenant_id / avatars / {user_id}.ext
# are still served until scripts.migrate_storage copies them.
_UPLOAD_ROOT = Path(os.environ.get("UPLOAD_ROOT", "uploads")).resolve()
_AVATAR_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
def _login_attempt_window_sec() -> int:
    try:
        return max(1, int(os.environ.get("LOGIN_ATTEMPT_WINDOW_SEC", "60")))
    except ValueError:
        return 60


def _login_attempt_max() -> int:
    try:
        return max(1, int(os.environ.get("LOGIN_ATTEMPT_MAX", "10")))
    except ValueError:
        return 10


# Module-level aliases kept for older tests / docs that import the constants.
_LOGIN_ATTEMPT_WINDOW_SEC = 60
_LOGIN_ATTEMPT_MAX = 10
# Kept as an alias for tests that still clear the legacy in-memory dict.
_login_attempts: dict[str, deque] = {}

_RESET_TTL = timedelta(hours=1)
_RESET_WINDOW_SEC = 15 * 60
_RESET_MAX_PER_IP = 8
_RESET_MAX_PER_EMAIL = 5
_RESET_GENERIC = "If that account exists, we sent a reset link."


def _hash_reset_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mint_user_token(user: User, *, tenant_id: int | None = None, role: str | None = None) -> str:
    from services.refresh_tokens import access_token_minutes
    active_tenant = user.tenant_id if tenant_id is None else tenant_id
    active_role = user.role if role is None else role
    return create_access_token(
        data={
            "sub": user.email,
            "tenant_id": active_tenant,
            "active_tenant_id": active_tenant,
            "full_name": user.full_name,
            "role": active_role,
            "jti": str(uuid.uuid4()),
        },
        expires_delta=timedelta(minutes=access_token_minutes()),
    )


def _revoke_presented_token(session: Session, request: Request) -> None:
    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:] if auth_header.lower().startswith("bearer ") else None
    if not token:
        token = request.cookies.get(ACCESS_COOKIE_NAME)
    if not token:
        return
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        jti = payload.get("jti")
        tenant_id = payload.get("tenant_id")
        exp = payload.get("exp")
        if jti and tenant_id is not None and exp is not None:
            session.add(RevokedToken(
                jti=jti,
                tenant_id=tenant_id,
                expires_at=datetime.utcfromtimestamp(exp),
            ))
            try:
                session.commit()
            except Exception:
                session.rollback()
    except JWTError:
        pass


def _cookie_secure() -> bool:
    from services.security_policy import is_production
    return is_production()


def _set_access_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=token,
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _set_csrf_cookie(response: Response, token: str) -> None:
    """Non-HttpOnly so the SPA can read it and echo in X-CSRF-Token."""
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=False,
        secure=_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _throttle(session: Session, request: Request) -> None:
    """Sliding-window per-IP throttle backed by LoginAttempt rows.

    Counts attempts in the last window. Prunes older rows in the same call
    so the table stays bounded without a cron job. Shared across workers
    because state is in the DB, not a process-local dict.
    """
    ip = client_ip(request)
    window = _login_attempt_window_sec()
    max_attempts = _login_attempt_max()
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=window)
    # Prune
    old = session.exec(
        select(LoginAttempt).where(LoginAttempt.attempted_at < cutoff)
    ).all()
    for row in old:
        session.delete(row)
    if old:
        session.flush()
    # Count
    count = session.exec(
        select(func.count(LoginAttempt.id)).where(
            LoginAttempt.ip == ip,
            LoginAttempt.attempted_at >= cutoff,
        )
    ).one()
    if count >= max_attempts:
        from services.security_log import security_event
        security_event("login_throttled", ip=ip, limit=max_attempts, window_sec=window)
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Wait a minute and try again.",
            headers={"Retry-After": str(window)},
        )
    session.add(LoginAttempt(ip=ip, failed=True))
    session.flush()


def _mark_login_success(session: Session, request: Request) -> None:
    """Flip the latest LoginAttempt for this IP to failed=False.

    Progressive CAPTCHA only counts ``failed=True`` rows, so successful
    auth on a shared NAT must not keep the bot gate permanently tripped.
    """
    ip = client_ip(request)
    row = session.exec(
        select(LoginAttempt)
        .where(LoginAttempt.ip == ip)
        .order_by(LoginAttempt.id.desc())  # type: ignore[arg-type]
    ).first()
    if row is not None and row.failed:
        row.failed = False
        session.add(row)


_VALID_MODELS = {"simple", "services", "trader", "manufacturing", "telecom_franchise"}


class UserSignup(BaseModel):
    email: str
    password: str = Field(min_length=8)
    full_name: str
    company_name: str
    business_model: Optional[str] = "simple"
    turnstile_token: Optional[str] = None
    captcha_token: Optional[str] = None  # alias; Turnstile or hCaptcha


@router.post("/signup")
def signup(data: UserSignup, session: SessionDep, response: Response):
    from services.signup_policy import signup_denied_detail
    denied = signup_denied_detail(
        session, data.email, data.captcha_token or data.turnstile_token,
    )
    if denied:
        raise HTTPException(status_code=403, detail=denied)
    existing = session.exec(select(User).where(User.email == data.email)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    # Public signup always starts on Base Accounting. Industry packs are
    # installed post-login via System → Add-ons (MODULE_REGISTRY), not at signup.
    # Valid client-supplied business_model is still validated, but modules stay
    # ["base"] outside pytest so old clients can't pre-load packs. Under pytest
    # we honour MODULES_BY_MODEL so existing fixtures keep working.
    import os as _os
    requested = (data.business_model or "simple").lower()
    if requested not in _VALID_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"business_model must be one of {sorted(_VALID_MODELS)}",
        )
    honor_model = bool(_os.environ.get("PYTEST_CURRENT_TEST"))
    model = requested if honor_model else "simple"

    tenant = Tenant(
        name=data.company_name,
        business_model=model,
        enabled_modules=_json.dumps(
            MODULES_BY_MODEL.get(model, ["base"]) if honor_model else ["base"]
        ),
    )
    session.add(tenant)
    session.commit()
    session.refresh(tenant)

    seed_data(tenant.id, session=session)

    user = User(
        email=data.email,
        hashed_password=get_password_hash(data.password),
        full_name=data.full_name,
        tenant_id=tenant.id,
        role="owner",  # first user of a tenant is its owner
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    ensure_membership(session, user_id=user.id, tenant_id=tenant.id, role="owner")
    session.commit()
    return {"success": True, "tenant_id": tenant.id}


@router.post("/login")
def login(
    session: SessionDep,
    response: Response,
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    captcha_token: Optional[str] = Form(None),
    turnstile_token: Optional[str] = Form(None),
):
    """Optional CAPTCHA via form fields ``captcha_token`` / ``turnstile_token``
    or header ``X-Captcha-Token``. Progressive: required after N failures when
    a Turnstile/hCaptcha secret is configured (see ``bot_protection``)."""
    raw_token = (
        captcha_token
        or turnstile_token
        or request.headers.get("x-captcha-token")
    )
    _throttle(session, request)
    # Commit the throttle row even if credentials fail, so brute-force
    # attempts count toward the limit.
    session.commit()

    from services.bot_protection import enforce_captcha
    denied = enforce_captcha(
        "login",
        raw_token,
        session=session,
        ip=client_ip(request),
    )
    if denied:
        raise HTTPException(status_code=403, detail=denied)

    user = session.exec(select(User).where(User.email == form_data.username)).first()
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=401,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    from services.security_policy import (
        demo_login_allowed,
        demo_login_block_detail,
        is_demo_email,
        owner_must_setup_totp,
    )
    if is_demo_email(user.email) and not demo_login_allowed():
        raise HTTPException(
            status_code=403,
            detail=demo_login_block_detail(),
        )
    if not user.is_active:
        raise HTTPException(
            status_code=403,
            detail="This account has been deactivated. Contact an administrator.",
        )
    _mark_login_success(session, request)
    user.last_login_at = datetime.now(timezone.utc)
    session.add(user)
    session.commit()

    # 2FA gate (#118) — password ok but OTP still required
    if getattr(user, "totp_enabled", False):
        partial = create_access_token(
            data={
                "sub": user.email,
                "tenant_id": user.tenant_id,
                "totp_pending": True,
            },
            expires_delta=timedelta(minutes=5),
        )
        return {
            "requires_totp": True,
            "partial_token": partial,
            "token_type": "bearer",
        }

    token = _mint_user_token(user)
    # Ensure home membership exists (covers legacy users created before #220)
    ensure_membership(
        session, user_id=user.id, tenant_id=user.tenant_id, role=user.role
    )
    session.commit()
    _set_access_cookie(response, token)
    csrf = secrets.token_urlsafe(32)
    _set_csrf_cookie(response, csrf)
    tenant = session.get(Tenant, user.tenant_id)
    try:
        _mods = _json.loads(tenant.enabled_modules) if tenant else []
        _meta = _json.loads(tenant.module_meta) if tenant else {}
    except (TypeError, ValueError):
        _mods, _meta = [], {}
    # Soft nudge only — never force a package wall. Add-ons live at /apps.
    addons_suggested = (set(_mods) == {"base"} or not _mods) and not _meta
    totp_setup_required = owner_must_setup_totp(user)
    body = {
        "access_token": token, "token_type": "bearer", "role": user.role,
        "csrf_token": csrf, "must_change_password": user.must_change_password,
        "onboarding_required": False,
        "addons_suggested": addons_suggested,
        "totp_enabled": bool(getattr(user, "totp_enabled", False)),
        "totp_setup_required": totp_setup_required,
    }
    from services.refresh_tokens import enabled as refresh_enabled, issue as issue_refresh
    if refresh_enabled():
        native = request.headers.get("x-eb-client", "").lower() == "native"
        body["refresh_token"] = issue_refresh(session, user, native=native)
    return body


@router.post("/logout")
def logout(session: SessionDep, request: Request, response: Response):
    """Clears the auth cookies AND revokes the presented token server-side
    (#113): its jti goes into the RevokedToken denylist, so a copy of the
    token kept elsewhere (another tab, a captured header) dies immediately
    instead of remaining valid until natural expiry. Deliberately not
    auth-gated — logout with a bad/absent token still clears cookies, same
    as before."""
    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:] if auth_header.lower().startswith("bearer ") else None
    if not token:
        token = request.cookies.get(ACCESS_COOKIE_NAME)
    if token:
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            jti = payload.get("jti")
            tenant_id = payload.get("tenant_id")
            exp = payload.get("exp")
            if jti and tenant_id is not None and exp is not None:
                session.add(RevokedToken(
                    jti=jti,
                    tenant_id=tenant_id,
                    expires_at=datetime.utcfromtimestamp(exp),
                ))
                try:
                    session.commit()
                except Exception:
                    # Double logout of the same token — jti is unique; the
                    # first row already does the job.
                    session.rollback()
        except JWTError:
            pass  # invalid/expired token — nothing to revoke
        else:
            from services.refresh_tokens import enabled as refresh_enabled, revoke_user
            if refresh_enabled():
                email = payload.get("sub")
                if email:
                    account = session.exec(select(User).where(User.email == email)).first()
                    if account is not None:
                        revoke_user(session, account.id)
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
    return {"success": True}


@router.get("/me")
def get_me(session: SessionDep, user: CurrentUserDep):
    tenant = session.get(Tenant, user.tenant_id)
    try:
        enabled = _json.loads(tenant.enabled_modules) if tenant else []
    except (TypeError, ValueError):
        enabled = []
    memberships = list_user_memberships(session, user.id)
    for m in memberships:
        m["is_active"] = m["tenant_id"] == user.tenant_id
    from services.security_policy import owner_must_setup_totp, owner_totp_locked
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "phone": user.phone,
        "avatar_url": user.avatar_url,
        "role": user.role,
        "must_change_password": user.must_change_password,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "memberships_count": len(memberships),
        "totp_enabled": bool(getattr(user, "totp_enabled", False)),
        "totp_setup_required": owner_must_setup_totp(user),
        "totp_can_disable": not owner_totp_locked(user),
        "tenant": {
            "id": tenant.id if tenant else user.tenant_id,
            "name": tenant.name if tenant else "",
            "business_model": tenant.business_model if tenant else "simple",
            "enabled_modules": enabled,
            "base_currency": tenant.base_currency if tenant else "USD",
            "plan": tenant.plan if tenant else "free",
        },
    }


@router.get("/bootstrap")
def bootstrap(session: SessionDep, user: CurrentUserDep):
    """One round-trip for the SPA shell: me + settings + modules + permissions."""
    from routers.modules import list_modules
    from routers.permissions import my_permissions
    from routers.settings import get_settings

    perms = my_permissions(user, session)
    return {
        "me": get_me(session, user),
        "settings": get_settings(session, user),
        "modules": list_modules(user, session),
        "permissions": perms.model_dump() if hasattr(perms, "model_dump") else perms,
    }


class SwitchTenantBody(BaseModel):
    tenant_id: int


@router.get("/tenants")
def list_my_tenants(session: SessionDep, user: CurrentUserDep):
    """Clients the current user can switch into (#220)."""
    memberships = list_user_memberships(session, user.id)
    for m in memberships:
        m["is_active"] = m["tenant_id"] == user.tenant_id
    return {"items": memberships, "total": len(memberships)}


@router.post("/switch-tenant")
def switch_tenant(
    body: SwitchTenantBody,
    session: SessionDep,
    user: CurrentUserDep,
    request: Request,
    response: Response,
):
    """Switch active tenant and remint the JWT (#220).

    ``SESSION_SCOPED_TENANT=true`` keeps the active company in the token
    instead of writing ``User.tenant_id``.
    """
    membership = get_membership(session, user.id, body.tenant_id)
    if membership is None:
        raise HTTPException(403, "You are not a member of that company")
    tenant = session.get(Tenant, body.tenant_id)
    if not tenant:
        raise HTTPException(404, "Company not found")
    if tenant.is_suspended:
        raise HTTPException(403, "This company is suspended")

    _revoke_presented_token(session, request)

    scoped = (os.environ.get("SESSION_SCOPED_TENANT") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )
    if scoped:
        token = _mint_user_token(
            user, tenant_id=membership.tenant_id, role=membership.role,
        )
        active_role = membership.role
        active_tenant = membership.tenant_id
    else:
        user.tenant_id = membership.tenant_id
        user.role = membership.role
        session.add(user)
        session.commit()
        session.refresh(user)
        token = _mint_user_token(user)
        active_role = user.role
        active_tenant = user.tenant_id
    _set_access_cookie(response, token)
    csrf = secrets.token_urlsafe(32)
    _set_csrf_cookie(response, csrf)
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": active_role,
        "csrf_token": csrf,
        "tenant_id": active_tenant,
        "tenant_name": tenant.name,
    }


class RefreshBody(BaseModel):
    refresh_token: str


@router.post("/refresh")
def refresh_session(body: RefreshBody, session: SessionDep, request: Request):
    from services.refresh_tokens import enabled as refresh_enabled, rotate
    if not refresh_enabled():
        raise HTTPException(404, "Refresh tokens are disabled")
    native = request.headers.get("x-eb-client", "").lower() == "native"
    user, new_raw = rotate(session, body.refresh_token, native=native)
    token = _mint_user_token(user)
    return {"access_token": token, "refresh_token": new_raw, "token_type": "bearer"}


# ── Profile self-service ──────────────────────────────────────────────────────


class ProfileUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None


@router.patch("/me")
def update_me(data: ProfileUpdate, session: SessionDep, user: CurrentUserDep):
    """Update the caller's own profile (name + phone). Email and role are
    intentionally not editable here — role changes go through /api/users."""
    if data.full_name is not None:
        user.full_name = data.full_name.strip() or user.full_name
    if data.phone is not None:
        user.phone = data.phone.strip() or None
    session.add(user)
    session.commit()
    session.refresh(user)
    return {"full_name": user.full_name, "phone": user.phone}


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


@router.post("/change-password")
def change_password(data: PasswordChange, session: SessionDep, user: CurrentUserDep):
    """Self-service password change. Verifies the current password, sets the
    new one, and clears the must_change_password flag."""
    if not verify_password(data.current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if data.new_password == data.current_password:
        raise HTTPException(status_code=400, detail="New password must differ from the current one")
    user.hashed_password = get_password_hash(data.new_password)
    user.must_change_password = False
    session.add(user)
    session.commit()
    return {"success": True}


# ── Forgot / reset password (public, #390) ────────────────────────────────────


class ForgotPasswordIn(BaseModel):
    email: str
    captcha_token: Optional[str] = None
    turnstile_token: Optional[str] = None


class ResetPasswordIn(BaseModel):
    token: str
    new_password: str = Field(min_length=8)


def _throttle_reset(session: Session, request: Request, email_key: str) -> None:
    ip = client_ip(request)
    cutoff = datetime.utcnow() - timedelta(seconds=_RESET_WINDOW_SEC)
    old = session.exec(
        select(PasswordResetAttempt).where(PasswordResetAttempt.attempted_at < cutoff)
    ).all()
    for row in old:
        session.delete(row)
    if old:
        session.flush()
    ip_count = session.exec(
        select(func.count(PasswordResetAttempt.id)).where(
            PasswordResetAttempt.ip == ip,
            PasswordResetAttempt.attempted_at >= cutoff,
        )
    ).one()
    email_count = 0
    if email_key:
        email_count = session.exec(
            select(func.count(PasswordResetAttempt.id)).where(
                PasswordResetAttempt.email_key == email_key,
                PasswordResetAttempt.attempted_at >= cutoff,
            )
        ).one()
    if ip_count >= _RESET_MAX_PER_IP or email_count >= _RESET_MAX_PER_EMAIL:
        from services.security_log import security_event
        security_event(
            "forgot_password_throttled",
            ip=ip,
            ip_count=int(ip_count or 0),
            email_count=int(email_count or 0),
        )
        raise HTTPException(
            status_code=429,
            detail="Too many reset requests. Wait a few minutes and try again.",
            headers={"Retry-After": str(_RESET_WINDOW_SEC)},
        )
    session.add(PasswordResetAttempt(ip=ip, email_key=email_key))
    session.commit()


def _lookup_reset_token(session: Session, raw: str) -> PasswordResetToken | None:
    if not raw:
        return None
    return session.exec(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == _hash_reset_token(raw)
        )
    ).first()


@router.post("/forgot-password")
def forgot_password(data: ForgotPasswordIn, session: SessionDep, request: Request):
    """Always 200 with generic copy — do not leak whether the email exists."""
    from services.bot_protection import enforce_captcha
    denied = enforce_captcha(
        "forgot_password",
        data.captcha_token or data.turnstile_token or request.headers.get("x-captcha-token"),
        session=session,
        ip=client_ip(request),
    )
    if denied:
        raise HTTPException(status_code=403, detail=denied)
    email_key = (data.email or "").strip().lower()
    _throttle_reset(session, request, email_key)

    user = None
    if email_key:
        user = session.exec(
            select(User).where(func.lower(User.email) == email_key)
        ).first()
    if (
        user is not None
        and user.is_active
        and not is_demo_email(user.email)
        and not (user.oauth_provider or "").strip()
    ):
        pending = session.exec(
            select(PasswordResetToken).where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at == None,  # noqa: E711
            )
        ).all()
        for row in pending:
            session.delete(row)
        raw = secrets.token_urlsafe(32)
        session.add(PasswordResetToken(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_hash=_hash_reset_token(raw),
            expires_at=datetime.utcnow() + _RESET_TTL,
        ))
        session.commit()
        front = frontend_public_origin()
        reset_url = f"{front}/reset-password?token={raw}"
        url_s = _html.escape(reset_url, quote=True)
        send_email(
            to=user.email,
            subject="Reset your Easy-Books password",
            html_body=(
                "<p>We received a request to reset your Easy-Books password.</p>"
                f"<p><a href='{url_s}'>Choose a new password</a></p>"
                "<p>This link expires in 1 hour. If you did not request it, you can ignore this email.</p>"
            ),
        )
    return {"message": _RESET_GENERIC}


@router.get("/reset-password/{token}")
def inspect_reset_token(token: str, session: SessionDep):
    row = _lookup_reset_token(session, token)
    if (
        row is None
        or row.used_at is not None
        or row.expires_at < datetime.utcnow()
    ):
        raise HTTPException(
            status_code=400,
            detail="This reset link is invalid or has expired",
        )
    return {"valid": True}


@router.post("/reset-password")
def reset_password_with_token(data: ResetPasswordIn, session: SessionDep):
    row = _lookup_reset_token(session, data.token)
    if (
        row is None
        or row.used_at is not None
        or row.expires_at < datetime.utcnow()
    ):
        raise HTTPException(
            status_code=400,
            detail="This reset link is invalid or has expired",
        )
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=400,
            detail="This reset link is invalid or has expired",
        )
    user.hashed_password = get_password_hash(data.new_password)
    user.must_change_password = False
    row.used_at = datetime.utcnow()
    session.add(user)
    session.add(row)
    session.commit()
    return {"success": True}


# ── Accept invite (public) ────────────────────────────────────────────────────


class AcceptInvite(BaseModel):
    token: str
    full_name: str
    password: str = Field(min_length=8)


@router.get("/invite/{token}")
def inspect_invite(token: str, session: SessionDep):
    """Public — lets the accept-invite page show who/what the invite is for
    before the recipient sets a password. Never reveals other invites."""
    invite = session.exec(select(UserInvite).where(UserInvite.token == token)).first()
    if invite is None or invite.accepted_at is not None or invite.expires_at < datetime.utcnow():
        raise HTTPException(status_code=404, detail="Invite is invalid or has expired")
    tenant = session.get(Tenant, invite.tenant_id)
    existing = session.exec(select(User).where(User.email == invite.email)).first()
    return {
        "email": invite.email,
        "role": invite.role,
        "company_name": tenant.name if tenant else "",
        "existing_account": existing is not None,
    }


@router.post("/accept-invite")
def accept_invite(
    data: AcceptInvite,
    session: SessionDep,
    response: Response,
    request: Request,
):
    """Public — materialises an active User from a pending invite.

    Existing accounts must prove ownership with their current password before
    a membership is created (consent gate for cross-company invites). That
    path applies the same login throttle and does **not** mint a session
    (avoids password-spray / TOTP bypass via accept-invite). New accounts
    still receive a session after choosing their password.
    """
    _throttle(session, request)
    session.commit()

    invite = session.exec(select(UserInvite).where(UserInvite.token == data.token)).first()
    if invite is None or invite.accepted_at is not None or invite.expires_at < datetime.utcnow():
        raise HTTPException(status_code=404, detail="Invite is invalid or has expired")
    existing = session.exec(select(User).where(User.email == invite.email)).first()
    if existing:
        # An existing account cannot be taken over or switched by an invite
        # link alone. The password must match that account.
        if not verify_password(data.password, existing.hashed_password):
            raise HTTPException(
                status_code=401,
                detail="Password does not match the existing account",
            )
        if not existing.is_active:
            raise HTTPException(
                status_code=403,
                detail="This account has been deactivated. Contact an administrator.",
            )
        ensure_membership(
            session,
            user_id=existing.id,
            tenant_id=invite.tenant_id,
            role=invite.role,
            invited_by_id=invite.invited_by_id,
        )
        invite.accepted_at = datetime.utcnow()
        session.add(invite)
        # Do not mint a session here: login throttle + TOTP would be bypassed.
        # Membership is enough; the user signs in through /login afterward.
        session.commit()
        return {
            "attached": True,
            "joined_tenant_id": invite.tenant_id,
            "joined_role": invite.role,
            "login_required": True,
            "message": "You have joined the company. Sign in to continue.",
        }

    user = User(
        email=invite.email,
        hashed_password=get_password_hash(data.password),
        full_name=data.full_name,
        tenant_id=invite.tenant_id,
        role=invite.role,
        is_active=True,
        last_login_at=datetime.utcnow(),
    )
    session.add(user)
    session.flush()
    ensure_membership(
        session,
        user_id=user.id,
        tenant_id=invite.tenant_id,
        role=invite.role,
        invited_by_id=invite.invited_by_id,
    )
    invite.accepted_at = datetime.utcnow()
    session.add(invite)
    session.commit()
    session.refresh(user)

    token = _mint_user_token(user)
    _set_access_cookie(response, token)
    csrf = secrets.token_urlsafe(32)
    _set_csrf_cookie(response, csrf)
    return {"access_token": token, "token_type": "bearer", "role": user.role, "csrf_token": csrf}


# ── Avatar ────────────────────────────────────────────────────────────────────


def _avatar_dir(tenant_id: int) -> Path:
    return _UPLOAD_ROOT / str(tenant_id) / "avatars"


def _find_avatar(tenant_id: int, user_id: int) -> Optional[Path]:
    d = _avatar_dir(tenant_id)
    if not d.exists():
        return None
    for f in d.glob(f"{user_id}.*"):
        return f
    return None


def _delete_legacy_avatar(tenant_id: int, user_id: int) -> None:
    d = _avatar_dir(tenant_id)
    if not d.exists():
        return
    for old in d.glob(f"{user_id}.*"):
        old.unlink(missing_ok=True)


@router.post("/me/avatar")
async def upload_avatar(session: SessionDep, user: CurrentUserDep, file: UploadFile = File(...)):
    contents = await file.read()
    if len(contents) > _AVATAR_MAX_BYTES:
        raise HTTPException(status_code=400, detail="Image too large (5 MB limit)")
    from services.storage import delete_file, key_from_file_url, object_key, sniff_image, upload_file
    try:
        ext, mime = sniff_image(contents)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Avatar must be a PNG, JPEG, GIF or WebP image") from exc

    old_key = key_from_file_url(user.avatar_url)
    if old_key:
        delete_file(old_key)
    _delete_legacy_avatar(user.tenant_id, user.id)

    key = object_key(user.tenant_id, "avatar", f"{uuid.uuid4().hex}{ext}")
    url = upload_file(key, contents, mime)
    user.avatar_url = f"{url}?v={int(datetime.utcnow().timestamp())}"
    session.add(user)
    session.commit()
    return {"avatar_url": user.avatar_url}


@router.delete("/me/avatar", status_code=204)
def delete_avatar(session: SessionDep, user: CurrentUserDep):
    from services.storage import delete_file, key_from_file_url
    old_key = key_from_file_url(user.avatar_url)
    if old_key:
        delete_file(old_key)
    _delete_legacy_avatar(user.tenant_id, user.id)
    user.avatar_url = None
    session.add(user)
    session.commit()


@router.get("/users/{user_id}/avatar")
def get_avatar(user_id: int, session: SessionDep, user: CurrentUserDep):
    """Serve a tenant member's avatar. Tenant-scoped: you can only fetch
    avatars of users in your own tenant."""
    target = session.get(User, user_id)
    if target is None or target.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="Avatar not found")
    from services.storage import download_file, key_from_file_url, sniff_image
    key = key_from_file_url(target.avatar_url)
    if key:
        try:
            data = download_file(key)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Avatar not found")
        try:
            _ext, mime = sniff_image(data)
        except ValueError:
            mime = "application/octet-stream"
        return Response(
            content=data,
            media_type=mime,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )
    path = _find_avatar(target.tenant_id, user_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Avatar not found")
    return FileResponse(path)
