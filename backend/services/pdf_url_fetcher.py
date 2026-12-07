"""Restrictive WeasyPrint URL fetcher — data: only; no file:// or network.

Tenant Studio print templates can embed arbitrary HTML. WeasyPrint's default
fetcher allows file:// and unrestricted HTTP, which would let an admin read
server secrets (.env, /proc/self/environ) via PDF attachments. This fetcher
allows only data: URIs (inline logos/images).
"""
from __future__ import annotations

from urllib.parse import urlparse


class PdfUrlFetchError(ValueError):
    """Raised when a PDF resource URL is not allowed."""


def pdf_url_fetcher(url: str, timeout=10, ssl_context=None):  # noqa: ANN001
    """WeasyPrint-compatible url_fetcher: allow data: only."""
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme != "data":
        raise PdfUrlFetchError(
            f"Blocked PDF resource URL scheme '{scheme or 'none'}' "
            "(only data: URIs are allowed)"
        )
    # Decode data: via stdlib — avoid WeasyPrint's FileHandler/HTTPHandler.
    from urllib.request import urlopen

    with urlopen(url, timeout=timeout) as resp:  # data: only reaches DataHandler
        content_type = resp.headers.get_content_type() if resp.headers else "application/octet-stream"
        return {
            "string": resp.read(),
            "mime_type": content_type,
            "encoding": None,
            "redirected_url": url,
        }


def sanitize_print_html(html: str) -> str:
    """Strip attachment links and rewrite non-data resource URLs out of templates.

    Defense in depth alongside pdf_url_fetcher: reject/neutralize obvious
    file:// and network fetches before HTML is stored.
    """
    import re

    if not html:
        return html

    # Drop <link rel="attachment" …> entirely (WeasyPrint embeds local files).
    html = re.sub(
        r"""<link\b[^>]*\brel\s*=\s*['"]?attachment['"]?[^>]*>""",
        "<!-- attachment link removed -->",
        html,
        flags=re.IGNORECASE,
    )

    def _scrub_attr(match: re.Match) -> str:
        attr, quote, value = match.group(1), match.group(2), match.group(3)
        lowered = value.strip().lower()
        if lowered.startswith("data:"):
            return match.group(0)
        if lowered.startswith(("file:", "ftp:", "http:", "https:", "//")):
            return f'{attr}={quote}about:blank{quote}'
        return match.group(0)

    html = re.sub(
        r"""\b(href|src|xlink:href)\s*=\s*(['"])(.*?)\2""",
        _scrub_attr,
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    # CSS url(...) — keep only data:
    def _scrub_css_url(match: re.Match) -> str:
        value = match.group(2).strip().strip("'\"")
        if value.lower().startswith("data:"):
            return match.group(0)
        return "url(about:blank)"

    html = re.sub(
        r"""url\(\s*(['"]?)(.*?)\1\s*\)""",
        _scrub_css_url,
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return html
