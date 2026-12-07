"""Structured security-event logging (429s, captcha blocks, budget trips).

Emits one JSON object per line on stderr so desktop/office log collectors can
ship it without a logging framework. Never logs passwords, tokens, raw emails,
or Authorization headers — only coarse identifiers (IP, tenant/user ids, path).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any


def security_event(event: str, **fields: Any) -> None:
    """Write a single structured security event. Best-effort; never raises."""
    payload: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "component": "security",
        "event": event,
    }
    for key, value in fields.items():
        if value is None:
            continue
        # Defence in depth: drop anything that looks like a secret field name.
        lowered = key.lower()
        if any(s in lowered for s in ("password", "token", "secret", "authorization", "cookie", "api_key")):
            continue
        payload[key] = value
    try:
        print(json.dumps(payload, default=str), file=sys.stderr, flush=True)
    except Exception:
        pass
