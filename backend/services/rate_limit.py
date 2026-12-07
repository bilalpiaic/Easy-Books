"""Global + path-specific rate-limiting middleware.

Sliding-window limiter: Redis when REDIS_URL is set (shared across replicas),
in-memory fallback for desktop. Redis errors fail open (#427).

``RATE_LIMIT_ENABLED=false`` (or ``0``/``off``/``no``) disables every
middleware check — intended for offline desktop debugging. Defaults stay on;
generous ceilings mean normal desktop use never trips them.

Login keeps its own DB-backed throttle (LoginAttempt). The global unauth
bucket does **not** count login (so a login spray cannot starve other anon
routes, and vice versa); a dedicated path rule still caps login/IP.

``/api/v1/*`` aliases (remounted in ``main.py``) share the same path rules as
``/api/*`` — matching runs on a canonical path with the ``/v1`` segment stripped.
"""
from __future__ import annotations

import os
from collections import defaultdict, deque

from fastapi import Request
from jose import JWTError, jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from auth import ALGORITHM, SECRET_KEY
from services.client_ip import client_ip
from services.security_log import security_event
from services.sliding_window import allow_info

_WINDOW_SECONDS = 60

# Probe / docs endpoints stay fully exempt — exact canonical paths only
# (never suffix-match, or ``/api/x/health/live`` would skip every limiter).
_PROBE_EXACT = {
    "/docs",
    "/openapi.json",
    "/api/version",
    "/api/health/live",
    "/api/health/ready",
}

# Paths counted only by their dedicated rule (not the general anon/auth bucket).
# Stored as canonical (/api/...) forms — see ``canonical_api_path``.
_SKIP_GENERAL = {
    "/api/auth/login",
    "/api/auth/signup",
    "/api/auth/forgot-password",
    "/api/auth/reset-password",
    "/api/auth/accept-invite",
    "/api/auth/totp/verify",
    "/api/health",  # dedicated RATE_LIMIT_HEALTH_PER_MIN only — not /health/*
}


# (canonical match, methods|None, env, default_per_min)
# match: exact path under /api/..., or prefix ending with /
_PATH_RULES: list[tuple[str, set[str] | None, str, int]] = [
    ("/api/auth/login", {"POST"}, "RATE_LIMIT_LOGIN_PER_MIN", 20),
    ("/api/auth/signup", {"POST"}, "RATE_LIMIT_SIGNUP_PER_MIN", 5),
    ("/api/auth/forgot-password", {"POST"}, "RATE_LIMIT_FORGOT_PASSWORD_PER_MIN", 5),
    ("/api/auth/reset-password", {"POST"}, "RATE_LIMIT_RESET_PASSWORD_PER_MIN", 10),
    ("/api/auth/accept-invite", {"POST"}, "RATE_LIMIT_ACCEPT_INVITE_PER_MIN", 10),
    ("/api/auth/totp/verify", {"POST"}, "RATE_LIMIT_TOTP_PER_MIN", 10),
    ("/api/auth/totp/enable", {"POST"}, "RATE_LIMIT_TOTP_PER_MIN", 10),
    ("/api/ai/chat", {"POST"}, "RATE_LIMIT_AI_CHAT_PER_MIN", 30),
    ("/api/portal/", None, "RATE_LIMIT_PORTAL_PER_MIN", 60),
    ("/api/health", None, "RATE_LIMIT_HEALTH_PER_MIN", 120),
]


_AUTH_BUCKETS: dict[tuple, deque] = defaultdict(deque)
_ANON_BUCKETS: dict[object, deque] = defaultdict(deque)
_PATH_BUCKETS: dict[tuple, deque] = defaultdict(deque)
_IP_AUTH_BUCKETS: dict[object, deque] = defaultdict(deque)


def rate_limit_enabled() -> bool:
    raw = (os.environ.get("RATE_LIMIT_ENABLED") or "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _int_env(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def canonical_api_path(path: str) -> str:
    """Map ``/api/v1/foo`` → ``/api/foo`` so v1 aliases share the same rules."""
    if path.startswith("/api/v1/") or path == "/api/v1":
        return "/api/" + path[len("/api/v1/"):] if path.startswith("/api/v1/") else "/api"
    return path


def _exempt_probe(path: str) -> bool:
    """True only for exact probe/docs paths (after /api/v1 → /api canonicalize)."""
    return canonical_api_path(path) in _PROBE_EXACT


def _resolve_identity(request: Request) -> tuple[str, object]:
    """Returns ("auth", (tenant_id, sub)) for a decodable JWT, else
    ("anon", client_ip)."""
    auth_header = request.headers.get("authorization", "")
    token = None
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:]
    if not token:
        token = request.cookies.get("eb_access")
    if token:
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            tenant_id = payload.get("tenant_id")
            sub = payload.get("sub")
            if tenant_id is not None and sub is not None:
                return "auth", (tenant_id, sub)
        except JWTError:
            pass
    return "anon", client_ip(request)


def _match_path_rules(path: str, method: str) -> list[tuple[str, int]]:
    """Return list of (scope_key, limit) for matching path rules.

    Matching uses the canonical ``/api/...`` form so ``/api/v1/...`` aliases
    hit the same dedicated buckets.
    """
    matched: list[tuple[str, int]] = []
    method_u = method.upper()
    canon = canonical_api_path(path)
    for match, methods, env_name, default in _PATH_RULES:
        if methods is not None and method_u not in methods:
            continue
        if match.endswith("/"):
            ok = canon.startswith(match) or canon == match.rstrip("/")
        else:
            ok = canon == match
        if not ok:
            continue
        # Scope keyed by canonical match so /api and /api/v1 share one bucket.
        matched.append((f"path:{match}:{method_u}", _int_env(env_name, default)))
    return matched


def _skips_general(path: str) -> bool:
    canon = canonical_api_path(path)
    if canon in _SKIP_GENERAL:
        return True
    # Portal uses a dedicated prefix rule; everything under it skips general.
    if canon.startswith("/api/portal/") or canon == "/api/portal":
        return True
    # /api/health/live|ready are fully exempt via _exempt_probe.
    # Other /api/health/* fall through to the general anon/auth buckets.
    return False


def _log_identity(kind: str, key) -> str:
    """Coarse identity for security logs — never raw JWT email (sub)."""
    import hashlib
    if kind == "auth" and isinstance(key, tuple) and len(key) >= 2:
        tenant_id, sub = key[0], key[1]
        digest = hashlib.sha256(str(sub).encode("utf-8")).hexdigest()[:12]
        return f"tenant={tenant_id}:sub_sha={digest}"
    if kind in ("anon", "auth_ip", "path"):
        return f"ip={str(key)[:64]}"
    return str(key)[:64]


def _deny(detail: str, retry_after: int, *, path: str, kind: str, key, limit: int) -> JSONResponse:
    retry = max(1, int(retry_after or _WINDOW_SECONDS))
    security_event(
        "rate_limited",
        path=path,
        kind=kind,
        limit=limit,
        retry_after=retry,
        identity=_log_identity(kind, key),
    )
    return JSONResponse(
        {"detail": detail},
        status_code=429,
        headers={"Retry-After": str(retry)},
    )


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not rate_limit_enabled():
            return await call_next(request)

        path = request.url.path
        if _exempt_probe(path):
            return await call_next(request)

        ip = client_ip(request)

        # ── Path-specific stricter limits (keyed by IP) ─────────────────
        for scope, limit in _match_path_rules(path, request.method):
            ok, retry = allow_info(
                scope, ip, limit=limit, window=_WINDOW_SECONDS, memory=_PATH_BUCKETS,
            )
            if not ok:
                return _deny(
                    f"Rate limit exceeded ({limit}/minute for this endpoint). Try again shortly.",
                    retry,
                    path=path,
                    kind="path",
                    key=ip,
                    limit=limit,
                )

        # Surfaces with dedicated path rules skip the general anon/auth buckets
        # so a drained global bucket cannot starve login/health/portal.
        if _skips_general(path):
            return await call_next(request)

        kind, key = _resolve_identity(request)
        if kind == "auth":
            limit = _int_env("RATE_LIMIT_AUTHENTICATED_PER_MIN", 1000)
            ok, retry = allow_info(
                "auth", key, limit=limit, window=_WINDOW_SECONDS, memory=_AUTH_BUCKETS,
            )
            if not ok:
                return _deny(
                    f"Rate limit exceeded ({limit}/minute). Try again shortly.",
                    retry,
                    path=path,
                    kind="auth",
                    key=key,
                    limit=limit,
                )
            # Dual limit: also cap by IP so a stolen cookie spray is bounded.
            ip_limit = _int_env("RATE_LIMIT_AUTH_IP_PER_MIN", 2000)
            ok_ip, retry_ip = allow_info(
                "auth_ip", ip, limit=ip_limit, window=_WINDOW_SECONDS, memory=_IP_AUTH_BUCKETS,
            )
            if not ok_ip:
                return _deny(
                    f"Rate limit exceeded ({ip_limit}/minute per IP). Try again shortly.",
                    retry_ip,
                    path=path,
                    kind="auth_ip",
                    key=ip,
                    limit=ip_limit,
                )
        else:
            limit = _int_env("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", 100)
            ok, retry = allow_info(
                "anon", key, limit=limit, window=_WINDOW_SECONDS, memory=_ANON_BUCKETS,
            )
            if not ok:
                return _deny(
                    f"Rate limit exceeded ({limit}/minute). Try again shortly.",
                    retry,
                    path=path,
                    kind="anon",
                    key=key,
                    limit=limit,
                )
        return await call_next(request)
