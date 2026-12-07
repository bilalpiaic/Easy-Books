"""Pending AI write actions — model proposes; user confirms via REST (#H1/H2).

Write tools never mutate immediately. They stash a short-lived pending action
keyed by a random id; ``POST /api/ai/confirm-write`` (authenticated, RBAC
checked again) is the only path that executes the mutation. The LLM cannot
call that endpoint.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

_TTL_SECONDS = 15 * 60
_LOCK = threading.Lock()
_PENDING: dict[str, "PendingWrite"] = {}


@dataclass
class PendingWrite:
    action_id: str
    tenant_id: int
    user_id: int
    tool_name: str
    tool_input: dict
    preview: dict
    created_at: float
    executor: Callable  # (session, user, tool_input) -> Any


def _purge_locked(now: float | None = None) -> None:
    now = now or time.time()
    dead = [k for k, v in _PENDING.items() if now - v.created_at > _TTL_SECONDS]
    for k in dead:
        _PENDING.pop(k, None)


def create_pending(
    *,
    tenant_id: int,
    user_id: int,
    tool_name: str,
    tool_input: dict,
    preview: dict,
    executor: Callable,
) -> dict:
    action_id = secrets.token_urlsafe(24)
    with _LOCK:
        _purge_locked()
        _PENDING[action_id] = PendingWrite(
            action_id=action_id,
            tenant_id=tenant_id,
            user_id=user_id,
            tool_name=tool_name,
            tool_input=tool_input,
            preview=preview,
            created_at=time.time(),
            executor=executor,
        )
    return {
        "needs_confirmation": True,
        "action_id": action_id,
        "tool": tool_name,
        "preview": preview,
        "message": (
            "This write requires your explicit confirmation in the UI before "
            "it will run. It has not been applied yet."
        ),
    }


def get_pending(action_id: str) -> Optional[PendingWrite]:
    with _LOCK:
        _purge_locked()
        return _PENDING.get(action_id)


def pop_pending(action_id: str) -> Optional[PendingWrite]:
    with _LOCK:
        _purge_locked()
        return _PENDING.pop(action_id, None)


def clear_all() -> None:
    """Test helper."""
    with _LOCK:
        _PENDING.clear()
