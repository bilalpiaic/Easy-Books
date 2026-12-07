"""AI/LLM cost and abuse budgets beyond the hourly request cap.

Tracks per-user and per-tenant request + estimated-token budgets over daily
and monthly windows via ``services.sliding_window`` (Redis when REDIS_URL is
set, in-memory otherwise). Desktop with zero config uses generous defaults
that normal use never hits.
"""
from __future__ import annotations

import os
from collections import defaultdict, deque
from typing import Any, Iterable, Sequence

from fastapi import HTTPException

from services.security_log import security_event
from services.sliding_window import allow, consume

# Separate memory maps so tests can clear them without touching the global RL.
_REQ_BUCKETS: dict[Any, deque] = defaultdict(deque)
_TOK_BUCKETS: dict[Any, deque] = defaultdict(deque)

# Specialist tool results are truncated at 15k chars; up to AI_MAX_STEPS loops.
_TOOL_RESULT_CHARS = 15_000


def reset_budgets() -> None:
    _REQ_BUCKETS.clear()
    _TOK_BUCKETS.clear()


def _int_env(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def max_message_chars() -> int:
    return _int_env("AI_MAX_MESSAGE_CHARS", 4000)


def max_tool_steps() -> int:
    return _int_env("AI_MAX_STEPS", 6)


def request_timeout_sec() -> float:
    """Per-request wall-clock budget for the chat pipeline. 0 disables."""
    return float(_int_env("AI_REQUEST_TIMEOUT_SEC", 120))


def _chars_to_tokens(chars: int) -> int:
    return max(0, chars // 4)


def estimate_tokens(
    message: str,
    *,
    history: Sequence[str] | None = None,
    system_prompt: str | None = None,
    pipeline_max_tokens: int = 7674,
) -> int:
    """Conservative token estimate for one chat turn.

    Includes the current message, prior history turns (already truncated by
    the caller), system prompt, a tool-result ceiling for the specialist
    loop, and the pipeline ``max_tokens`` sum across triage/reviewer/
    specialist/drafting (30+1500+2048+4096 ≈ 7674). Exact provider usage is
    not always available mid-stream; this is a cost guard, not a bill.
    """
    prompt_chars = len(message or "")
    if history:
        prompt_chars += sum(len(h or "") for h in history)
    if system_prompt:
        prompt_chars += len(system_prompt)
    else:
        # Typical company system prompt without fetching settings.
        prompt_chars += _int_env("AI_ESTIMATED_SYSTEM_CHARS", 800)

    tool_chars = _int_env(
        "AI_ESTIMATED_TOOL_CHARS",
        max_tool_steps() * _TOOL_RESULT_CHARS,
    )
    return (
        max(1, _chars_to_tokens(prompt_chars))
        + _chars_to_tokens(tool_chars)
        + pipeline_max_tokens
    )


def _period_seconds(kind: str) -> int:
    return 86400 if kind == "day" else 86400 * 31


def check_and_consume(
    *,
    tenant_id: int,
    user_id: int,
    message: str,
    history: Iterable[str] | None = None,
    system_prompt: str | None = None,
) -> dict[str, Any]:
    """Raise HTTP 429 if any budget is exhausted; otherwise consume one turn.

    Returns a small dict of the limits applied (for structured 429 bodies /
    tests). ``AI_BUDGETS_ENABLED=false`` skips all checks (desktop override).
    """
    if (os.environ.get("AI_BUDGETS_ENABLED") or "true").strip().lower() in (
        "0", "false", "no", "off",
    ):
        return {"enabled": False}

    hist_list = list(history) if history is not None else None
    tokens = estimate_tokens(message, history=hist_list, system_prompt=system_prompt)
    checks = [
        ("user_day_req", "AI_USER_REQUESTS_PER_DAY", 200, "day", 1, (tenant_id, user_id), _REQ_BUCKETS),
        ("tenant_day_req", "AI_TENANT_REQUESTS_PER_DAY", 1000, "day", 1, tenant_id, _REQ_BUCKETS),
        ("user_month_req", "AI_USER_REQUESTS_PER_MONTH", 4000, "month", 1, (tenant_id, user_id, "m"), _REQ_BUCKETS),
        ("tenant_month_req", "AI_TENANT_REQUESTS_PER_MONTH", 20000, "month", 1, (tenant_id, "m"), _REQ_BUCKETS),
        ("user_day_tok", "AI_USER_TOKENS_PER_DAY", 500_000, "day", tokens, (tenant_id, user_id, "t"), _TOK_BUCKETS),
        ("tenant_day_tok", "AI_TENANT_TOKENS_PER_DAY", 2_000_000, "day", tokens, (tenant_id, "t"), _TOK_BUCKETS),
        ("user_month_tok", "AI_USER_TOKENS_PER_MONTH", 8_000_000, "month", tokens, (tenant_id, user_id, "tm"), _TOK_BUCKETS),
        ("tenant_month_tok", "AI_TENANT_TOKENS_PER_MONTH", 40_000_000, "month", tokens, (tenant_id, "tm"), _TOK_BUCKETS),
    ]

    applied: dict[str, Any] = {"enabled": True, "estimated_tokens": tokens}
    for name, env_name, default, period, amount, identity, memory in checks:
        limit = _int_env(env_name, default)
        applied[name] = limit
        if limit <= 0:
            continue
        window = _period_seconds(period)
        ok = consume(
            f"ai_budget:{name}",
            identity,
            amount=amount,
            limit=limit,
            window=window,
            memory=memory,
        )
        if not ok:
            security_event(
                "ai_budget_exceeded",
                budget=name,
                limit=limit,
                tenant_id=tenant_id,
                user_id=user_id,
                estimated_tokens=tokens,
            )
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "ai_budget_exceeded",
                    "budget": name,
                    "message": (
                        f"AI {period}ly budget reached ({name} limit {limit}). "
                        "Try again later or raise the limit in environment settings."
                    ),
                    "limit": limit,
                    "estimated_tokens": tokens,
                },
                headers={"Retry-After": str(min(window, 3600))},
            )
    return applied


# Re-export allow for callers that only need a simple hit (tests).
__all__ = [
    "check_and_consume",
    "estimate_tokens",
    "max_message_chars",
    "max_tool_steps",
    "request_timeout_sec",
    "reset_budgets",
    "allow",
]
