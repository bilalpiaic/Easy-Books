"""Safe outbound HTTP for tenant-controlled URLs (ecommerce SSRF hardening).

Validates https + public DNS before connect, refuses private redirect targets,
and never returns raw response bodies to callers (use status-only errors).
"""
from __future__ import annotations

import ipaddress
import json
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from services.ssrf import public_url_error


class SafeFetchError(RuntimeError):
    """Outbound fetch failed or was blocked — message is safe to show users."""


def normalize_https_url(raw: str, *, default_path: str = "") -> str:
    """Normalize a shop/domain string to an absolute https URL."""
    value = (raw or "").strip().rstrip("/")
    if not value:
        raise SafeFetchError("URL is required")
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    if parsed.scheme.lower() != "https":
        raise SafeFetchError("URL must use https://")
    if not parsed.hostname:
        raise SafeFetchError("invalid url")
    if parsed.username or parsed.password:
        raise SafeFetchError("URL must not contain credentials")
    path = parsed.path or default_path or ""
    if path == "/" and not default_path:
        path = ""
    query = f"?{parsed.query}" if parsed.query else ""
    return f"https://{parsed.hostname}{f':{parsed.port}' if parsed.port else ''}{path}{query}"


def assert_safe_https_url(url: str) -> str:
    """Return the URL if it is https and resolves only to public addresses."""
    normalized = normalize_https_url(url)
    err = public_url_error(normalized, allow_loopback=False, https_only=True)
    if err:
        raise SafeFetchError(err)
    return normalized


def _resolve_public(hostname: str, port: int) -> list[tuple[socket.AddressFamily, str]]:
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SafeFetchError("DNS resolution failed") from exc
    allowed: list[tuple[socket.AddressFamily, str]] = []
    for info in infos:
        family, _type, _proto, _canon, sockaddr = info
        addr = sockaddr[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if (
            ip.is_loopback
            or ip.is_link_local
            or ip.is_private
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise SafeFetchError("URL resolves to a private or metadata address")
        allowed.append((family, addr))
    if not allowed:
        raise SafeFetchError("URL host is not allowed")
    return allowed


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise SafeFetchError(f"HTTP redirect {code} is not allowed")


def safe_urlopen(
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: float = 30,
) -> bytes:
    """GET/POST/PUT an https public URL without following redirects."""
    target = assert_safe_https_url(url)
    parsed = urlparse(target)
    assert parsed.hostname is not None
    port = parsed.port or 443
    # Re-check DNS immediately before connect (rebinding guard).
    _resolve_public(parsed.hostname, port)

    req = urllib.request.Request(
        target,
        data=data,
        headers=headers or {},
        method=method,
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.read()
    except SafeFetchError:
        raise
    except urllib.error.HTTPError as exc:
        # Drain body but never surface it.
        try:
            exc.read()
        except Exception:
            pass
        raise SafeFetchError(f"HTTP {exc.code}") from exc
    except Exception as exc:
        raise SafeFetchError("request failed") from exc


def safe_json(
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: float = 30,
) -> Any:
    raw = safe_urlopen(url, data=data, headers=headers, method=method, timeout=timeout)
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise SafeFetchError("invalid JSON response") from exc


def validate_shop_domain(raw: str, *, allow_empty: bool = False) -> str:
    """Validate ecommerce shop_domain at connect time; returns normalized host URL."""
    value = (raw or "").strip()
    if not value:
        if allow_empty:
            return ""
        raise SafeFetchError("shop_domain is required")
    # mock.local is offline-only and never fetched.
    lowered = value.lower().rstrip("/")
    if lowered in ("mock.local", "https://mock.local", "http://mock.local"):
        return "mock.local"
    return assert_safe_https_url(value)
