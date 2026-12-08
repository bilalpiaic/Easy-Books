"""Request-size / query / pagination hardening middleware.

Rejects oversized bodies (Content-Length **and** chunked Transfer-Encoding),
oversized query strings, and ``limit`` query values above ``MAX_PAGE_SIZE``.
Upload routes get a higher body ceiling. Does nothing invasive for normal
traffic.

``/api/v1/*`` aliases are treated like ``/api/*`` for upload-path detection.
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

_BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _canonical_api_path(path: str) -> str:
    if path.startswith("/api/v1/") or path == "/api/v1":
        return "/api/" + path[len("/api/v1/"):] if path.startswith("/api/v1/") else "/api"
    return path


def _is_upload_path(path: str) -> bool:
    """True only for exact upload roots or their path children.

    Requires a ``/`` boundary so ``/api/backup`` does not match ``/api/backups``
    and ``/api/agent`` does not match ``/api/agency``.
    """
    canon = _canonical_api_path(path)
    return any(canon == p or canon.startswith(p + "/") for p in _UPLOAD_PREFIXES)


def _ceiling_for(path: str) -> int:
    return max_upload_body_bytes() if _is_upload_path(path) else max_request_body_bytes()


async def _read_body_capped(request: Request, ceiling: int) -> tuple[bytes | None, JSONResponse | None]:
    """Read the request body, rejecting once ``ceiling`` is exceeded.

    Returns ``(body, None)`` on success or ``(None, 413 response)`` on overflow.
    Re-injects nothing — caller must replace ``request._receive`` when body
    is returned so downstream handlers still see the payload.
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if ceiling > 0 and total > ceiling:
            security_event(
                "body_too_large",
                path=request.url.path,
                content_length=total,
                limit=ceiling,
                upload=_is_upload_path(request.url.path),
                transfer="streamed",
            )
            return None, JSONResponse(
                {"detail": f"Request body too large (max {ceiling} bytes)."},
                status_code=413,
            )
        chunks.append(chunk)
    return b"".join(chunks), None


def _reinject_body(request: Request, body: bytes) -> None:
    """Make a previously-consumed body available to the next ASGI consumer."""
    state = {"sent": False}

    async def receive():
        if not state["sent"]:
            state["sent"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    request._receive = receive  # noqa: SLF001 — Starlette public pattern for body replay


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
        # Use Starlette's decoded query params (same binding FastAPI uses), not
        # a raw ``"limit=" in query`` substring check — percent-encoded names
        # like ``l%69mit`` / ``%6Cimit`` decode to ``limit`` and would otherwise
        # skip this gate.
        # Check *every* duplicate (getlist), reject non-positive values
        # (SQLite ``LIMIT -1`` is unbounded), and reject values above MAX_PAGE_SIZE.
        limits = request.query_params.getlist("limit")
        if limits:
            try:
                page_max = max_page_size()
                for raw_lim in limits:
                    lim = int(raw_lim)
                    if lim < 1:
                        security_event(
                            "page_size_rejected",
                            path=path,
                            limit=lim,
                            max_page_size=page_max,
                            reason="non_positive",
                        )
                        return JSONResponse(
                            {"detail": "limit must be a positive integer."},
                            status_code=400,
                        )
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

        ceiling = _ceiling_for(path)
        cl = request.headers.get("content-length")
        te = (request.headers.get("transfer-encoding") or "").lower()
        te_chunked = "chunked" in te

        # RFC 7230: CL + TE together is ambiguous; TE wins in many stacks
        # (uvicorn/h11). Reject so a small CL cannot smuggle a large chunked body.
        if cl is not None and te_chunked:
            security_event(
                "ambiguous_body_framing",
                path=path,
                content_length=cl,
                transfer_encoding=te[:80],
            )
            return JSONResponse(
                {"detail": "Ambiguous body framing (Content-Length with Transfer-Encoding)."},
                status_code=400,
            )

        if cl is not None:
            try:
                size = int(cl)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
            if ceiling > 0 and size > ceiling:
                security_event(
                    "body_too_large",
                    path=path,
                    content_length=size,
                    limit=ceiling,
                    upload=_is_upload_path(path),
                    transfer="content-length",
                )
                return JSONResponse(
                    {"detail": f"Request body too large (max {ceiling} bytes)."},
                    status_code=413,
                )
            # Trusted CL under the ceiling, no TE — pass through without buffering.
            return await call_next(request)

        # No Content-Length (chunked / missing). Stream-read with a hard cap so
        # Transfer-Encoding: chunked cannot bypass the advertised body limit.
        if request.method.upper() in _BODY_METHODS and ceiling > 0:
            if te_chunked or te or request.headers.get("content-type"):
                body, err = await _read_body_capped(request, ceiling)
                if err is not None:
                    return err
                assert body is not None
                _reinject_body(request, body)

        return await call_next(request)
