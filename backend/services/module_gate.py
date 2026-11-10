"""Module kill switch (#430).

``DISABLED_MODULES`` is a comma-separated list. A disabled module 404s at the
API (including ``/api/v1`` aliases, which copy route dependencies) and cannot
be installed.
"""
from __future__ import annotations

import os

from fastapi import HTTPException


def disabled_modules() -> set[str]:
    raw = os.environ.get("DISABLED_MODULES") or ""
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def module_disabled(module_id: str) -> bool:
    return (module_id or "").strip().lower() in disabled_modules()


def disabled_module_dep(module_id: str):
    def _dep() -> None:
        if module_disabled(module_id):
            raise HTTPException(status_code=404, detail="Not found")

    return _dep
