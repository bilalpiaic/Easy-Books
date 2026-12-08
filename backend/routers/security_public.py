"""Unauthenticated public security config (CAPTCHA site key, etc.)."""
from __future__ import annotations

from fastapi import APIRouter, Request

from routers.common import SessionDep
from services.bot_protection import public_config
from services.client_ip import client_ip

router = APIRouter(prefix="/api/security", tags=["security"])


@router.get("/public-config")
def security_public_config(session: SessionDep, request: Request):
    """Frontend reads this to decide whether to render a CAPTCHA widget.

    Never returns secrets — only the provider name and site key.
    ``captcha.required_now`` is True when the progressive gate is already
    tripped for this client IP (so login / forgot-password can show the
    widget before the next POST fails).
    """
    return public_config(session=session, ip=client_ip(request))
