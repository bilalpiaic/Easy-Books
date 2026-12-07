"""Request-size / query / pagination hardening middleware.

Rejects oversized bodies (Content-Length), oversized query strings, and
``limit`` query values above ``MAX_PAGE_SIZE``. Upload routes get a higher
body ceiling. Does nothing invasive for normal traffic.
"""
from __future__ import annotations

import os

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from services.security_log import security_event


def _int_env(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def hardening_enabled() -> bool:
    raw = (os.environ.get("REQUEST_HARDENING_ENABLED") or "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def max_request_body_bytes() -> int:
    return _int_env("MAX_REQUEST_BODY_BYTES", 1_048_576)  # 1 MiB


def max_upload_body_bytes() -> int:
    # Slightly above attachments.MAX_UPLOAD_BYTES default (25 MiB).
    return _int_env("MAX_UPLOAD_BODY_BYTES", 26 * 1024 * 1024)


def max_query_string_bytes() -> int:
    return _int_env("MAX_QUERY_STRING_BYTES", 2048)


def max_page_size() -> int:
    return _int_env("MAX_PAGE_SIZE", 500)


_UPLOAD_PREFIXES = (
    "/api/attachments",
    "/api/bank-imports",
    "/api/backup",
    "/api/auth/avatar",
    "/api/agent",
    "/api/imports",
)


def _is_upload_path(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") or path.startswith(p) for p in _UPLOAD_PREFIXES)


class RequestHardeningMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not hardening_enabled():
            return await call_next(request)

        path = request.url.path
        query = request.url.query or ""
        qmax = max_query_string_bytes()
        if qmax > 0 and len(query.encode("utf-8", errors="ignore")) > qmax:
            security_event("query_too_large", path=path, query_bytes=len(query), limit=qmax)
            return JSONResponse(
                {"detail": f"Query string too large (max {qmax} bytes)."},
                status_code=414,
            )

        # Pagination cap — reject absurd limit= values before they hit SQL.
        if "limit=" in query:
            try:
                from urllib.parse import parse_qs
                limits = parse_qs(query).get("limit", [])
                if limits:
                    lim = int(limits[0])
                    page_max = max_page_size()
                    if page_max > 0 and lim > page_max:
                        security_event(
                            "page_size_rejected",
                            path=path,
                            limit=lim,
                            max_page_size=page_max,
                        )
                        return JSONResponse(
                            {"detail": f"limit exceeds maximum page size ({page_max})."},
                            status_code=400,
                        )
            except ValueError:
                return JSONResponse({"detail": "Invalid limit parameter."}, status_code=400)

        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                size = int(cl)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
            ceiling = max_upload_body_bytes() if _is_upload_path(path) else max_request_body_bytes()
            if ceiling > 0 and size > ceiling:
                security_event(
                    "body_too_large",
                    path=path,
                    content_length=size,
                    limit=ceiling,
                    upload=_is_upload_path(path),
                )
                return JSONResponse(
                    {"detail": f"Request body too large (max {ceiling} bytes)."},
                    status_code=413,
                )

        return await call_next(request)
