"""Rotating refresh tokens (#432). Off until REFRESH_TOKENS_ENABLED=true.

Access tokens shrink to 15 minutes. Refresh tokens rotate on every use.
Presenting a revoked token revokes the whole family (reuse detection).
``X-EB-Client: native`` gets a longer refresh lifetime for desktop/mobile.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlmodel import Session, select

from models import RefreshToken, User

ACCESS_MINUTES = 15
_WEB_DAYS = 30
_NATIVE_DAYS = 90


def enabled() -> bool:
    return (os.environ.get("REFRESH_TOKENS_ENABLED") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def access_token_minutes() -> int:
    from auth import ACCESS_TOKEN_EXPIRE_MINUTES
    return ACCESS_MINUTES if enabled() else ACCESS_TOKEN_EXPIRE_MINUTES


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _days(native: bool) -> int:
    return _NATIVE_DAYS if native else _WEB_DAYS


def issue(session: Session, user: User, *, native: bool, family_id: str | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    session.add(RefreshToken(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_hash=_hash(raw),
        family_id=family_id or secrets.token_urlsafe(8),
        expires_at=datetime.utcnow() + timedelta(days=_days(native)),
    ))
    session.commit()
    return raw


def rotate(session: Session, raw: str, *, native: bool) -> tuple[User, str]:
    row = session.exec(
        select(RefreshToken).where(RefreshToken.token_hash == _hash(raw))
    ).first()
    if row is None:
        raise HTTPException(401, "Refresh token is not valid")
    if row.revoked_at is not None:
        _revoke_family(session, row.family_id)
        raise HTTPException(401, "Refresh token reuse detected")
    if row.expires_at < datetime.utcnow():
        raise HTTPException(401, "Refresh token expired")
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Refresh token is not valid")
    row.revoked_at = datetime.utcnow()
    session.add(row)
    session.commit()
    new_raw = issue(session, user, native=native, family_id=row.family_id)
    return user, new_raw


def revoke_user(session: Session, user_id: int) -> None:
    rows = session.exec(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at == None,  # noqa: E711
        )
    ).all()
    now = datetime.utcnow()
    for row in rows:
        row.revoked_at = now
        session.add(row)
    if rows:
        session.commit()


def _revoke_family(session: Session, family_id: str) -> None:
    rows = session.exec(
        select(RefreshToken).where(RefreshToken.family_id == family_id)
    ).all()
    now = datetime.utcnow()
    for row in rows:
        if row.revoked_at is None:
            row.revoked_at = now
            session.add(row)
    session.commit()
