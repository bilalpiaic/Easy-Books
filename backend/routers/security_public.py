"""Unauthenticated public security config (CAPTCHA site key, etc.)."""
from __future__ import annotations

from fastapi import APIRouter

from services.bot_protection import public_config

router = APIRouter(prefix="/api/security", tags=["security"])


@router.get("/public-config")
def security_public_config():
    """Frontend reads this to decide whether to render a CAPTCHA widget.

    Never returns secrets — only the provider name and site key.
    """
    return public_config()
