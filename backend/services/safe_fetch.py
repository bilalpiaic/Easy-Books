"""Safe outbound HTTP for tenant-controlled URLs (ecommerce SSRF hardening).

Validates https + public DNS before connect, **pins the resolved address**
for the TCP/TLS connect (no second DNS lookup → no rebinding race), refuses
redirects, and never returns raw response bodies to callers (status-only errors).
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
from typing import Any
from urllib.parse import urlparse

from services.ssrf import _BLOCKED_HOSTS, public_url_error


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
    lowered = hostname.lower().rstrip(".")
    if lowered in _BLOCKED_HOSTS:
        raise SafeFetchError("URL host is not allowed")
    # Literal IP hosts — check without DNS.
    try:
        lit = ipaddress.ip_address(hostname)
    except ValueError:
        lit = None
    if lit is not None:
        if (
            lit.is_loopback
            or lit.is_link_local
            or lit.is_private
            or lit.is_multicast
            or lit.is_reserved
            or lit.is_unspecified
        ):
            raise SafeFetchError("URL resolves to a private or metadata address")
        family = socket.AF_INET6 if lit.version == 6 else socket.AF_INET
        return [(family, str(lit))]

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


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that dials a pre-validated IP (SNI/Host stay on hostname)."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ):
        self._pinned_ip = pinned_ip
        super().__init__(host, port=port, timeout=timeout, context=context)

    def connect(self) -> None:  # noqa: D401 — dial pinned IP; SNI uses hostname
        # No HTTP proxy / CONNECT tunnel: proxies would reintroduce DNS.
        sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def safe_urlopen(
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: float = 30,
) -> bytes:
    """GET/POST/PUT an https public URL without following redirects.

    DNS is resolved **once**; the TCP/TLS connect uses that pinned address so a
    rebinding response cannot swap a private IP in after the safety check.
    """
    target = normalize_https_url(url)
    parsed = urlparse(target)
    assert parsed.hostname is not None
    hostname = parsed.hostname
    port = parsed.port or 443
    allowed = _resolve_public(hostname, port)
    # Prefer IPv4 when both are public; otherwise first allowed.
    _family, pinned_ip = next(
        ((f, a) for f, a in allowed if f == socket.AF_INET),
        allowed[0],
    )

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    req_headers = {k: v for k, v in (headers or {}).items()}
    # Host must remain the original name for vhosts; do not send the IP.
    if "Host" not in req_headers and "host" not in {k.lower() for k in req_headers}:
        req_headers["Host"] = hostname if parsed.port is None else f"{hostname}:{parsed.port}"

    context = ssl.create_default_context()
    conn = _PinnedHTTPSConnection(
        hostname,
        port,
        pinned_ip=pinned_ip,
        timeout=timeout,
        context=context,
    )
    try:
        conn.request(method, path, body=data, headers=req_headers)
        resp = conn.getresponse()
        body = resp.read()
        if 300 <= resp.status < 400:
            raise SafeFetchError(f"HTTP redirect {resp.status} is not allowed")
        if resp.status >= 400:
            raise SafeFetchError(f"HTTP {resp.status}")
        return body
    except SafeFetchError:
        raise
    except Exception as exc:
        raise SafeFetchError("request failed") from exc
    finally:
        conn.close()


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
