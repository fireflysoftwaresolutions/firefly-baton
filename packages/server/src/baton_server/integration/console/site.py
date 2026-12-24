"""The built console as the server serves it (ADR 0018): which paths are the console's, how long a browser may keep
each file, and the Content-Security-Policy of its answers.

- **The server's paths** stay the server's: ``/v1`` (the live stream ``/v1/stream`` included), ``/auth``, ``/mcp``
  (``/mcp/all`` included), ``/.well-known`` and ``/actuator``, matched by whole segments, so ``/authors`` is a
  console route.
- **Cache:** the bundles ``ng build`` names by their content (``main-ISZMU5GI.js``, ``chunk-B7n-n9W8.js``,
  ``styles-V2NV2SWX.css``) keep a year, immutable; the assets copied as they are (favicons, logos, the web
  manifest) are revalidated on every use; ``index.html`` is never stored, since each answer carries its own nonce.
- **Console routes:** a path with no file answers ``index.html``, so a reload of ``/board`` or ``/confirm/pcf_…``
  opens the console there; a missing file the browser asks for as a script, a style or an image (its last segment
  ends in an asset's extension and the request does not accept HTML) answers 404 instead of a page.
- **Policy:** scripts only from the console's origin plus the inline scripts ``index.html`` holds, allowed by their
  SHA-256 (``ng build`` writes the import map inline); calls and the live stream to the same origin; no plugins, no
  framing, a ``<base>`` and forms only to the same origin (the build's ``<base href="/">`` resolves the bundles of a
  nested route such as ``/p/acme/market-study``, so ``base-uri`` cannot be ``'none'``), Trusted Types for every
  script sink. Angular adds
  component styles as ``<style>`` elements and three templates set a static ``style`` attribute, which Chrome blocks
  under ``style-src 'self'``, so the enforced policy's styles allow ``'unsafe-inline'`` (D237); scripts never do
  (C-FE-01).
- **Style trial:** each ``index.html`` answer gets a fresh nonce (128 bits from ``secrets``) in place of
  ``NONCE_PLACEHOLDER`` (the root element's ``ngCspNonce``, so Angular's ``<style>`` elements carry it) and in a
  ``Content-Security-Policy-Report-Only`` header whose ``style-src`` allows that nonce and no inline style, its
  violations reported to ``/v1/csp-reports``.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from collections.abc import Sequence
from pathlib import PurePosixPath

SERVER_PREFIXES = ("/v1", "/auth", "/mcp", "/.well-known", "/actuator")
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
NEVER_STORED = "no-store"
INDEX = "index.html"
NONCE_PLACEHOLDER = "BATON_CSP_NONCE"
"""What ``index.html``'s root element names as its ``ngCspNonce``; every answer replaces it with its own nonce."""
REPORTS_PATH = "/v1/csp-reports"
NONCE_BYTES = 16

# A bundle named by its content: an 8-character hash before the extension, as ng build's outputHashing writes it.
_HASHED_BUNDLE = re.compile(r"-[A-Za-z0-9_-]{8}\.(?:js|mjs|css)$")
_INLINE_SCRIPT = re.compile(r"<script\b(?P<attributes>[^>]*)>(?P<text>.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
_SOURCE_ATTRIBUTE = re.compile(r"(?:^|\s)src\s*=", re.IGNORECASE)
_ASSET_EXTENSIONS = frozenset(
    {
        ".avif", ".css", ".gif", ".ico", ".jpeg", ".jpg", ".js", ".json", ".map", ".mjs", ".png", ".svg", ".ttf",
        ".txt", ".webmanifest", ".webp", ".woff", ".woff2",
    }
)  # fmt: skip


def is_server_path(path: str) -> bool:
    """Whether ``path`` belongs to the server's API, sign-in, MCP, discovery or actuator routes."""
    return any(path == prefix or path.startswith(prefix + "/") for prefix in SERVER_PREFIXES)


def cache_control(relative: str) -> str:
    """The ``Cache-Control`` of the build's file at ``relative`` (a POSIX path inside the build)."""
    return IMMUTABLE if _HASHED_BUNDLE.search(PurePosixPath(relative).name) else REVALIDATE


def opens_as_page(path: str, accept: str) -> bool:
    """Whether a path with no file answers the console's ``index.html``: a browser opening a page accepts HTML,
    and a console route's last segment ends in no asset extension."""
    return "text/html" in accept.lower() or PurePosixPath(path).suffix.lower() not in _ASSET_EXTENSIONS


def inline_script_hashes(html: str) -> tuple[str, ...]:
    """The CSP hash source (``sha256-…``) of each inline script in ``html``, in document order."""
    hashes: list[str] = []
    for script in _INLINE_SCRIPT.finditer(html):
        if _SOURCE_ATTRIBUTE.search(script["attributes"]):
            continue
        digest = hashlib.sha256(script["text"].encode()).digest()
        hashes.append("sha256-" + base64.b64encode(digest).decode("ascii"))
    return tuple(hashes)


def new_nonce() -> str:
    """A CSP nonce for one answer: 128 bits from ``secrets``, URL-safe base64 (a CSP ``base64-value``)."""
    return secrets.token_urlsafe(NONCE_BYTES)


def content_security_policy(script_hashes: Sequence[str], *, style_nonce: str | None = None) -> str:
    """The console's policy, allowing the inline scripts of its ``index.html`` by ``script_hashes``. With
    ``style_nonce``, the stricter style policy: styles only from the origin or with that nonce, its violations
    reported to ``REPORTS_PATH``."""
    scripts = " ".join(["'self'", *(f"'{value}'" for value in script_hashes)])
    styles = f"'self' 'nonce-{style_nonce}'" if style_nonce is not None else "'self' 'unsafe-inline'"
    directives = [
        "default-src 'self'",
        f"script-src {scripts}",
        f"style-src {styles}",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "require-trusted-types-for 'script'",
        "trusted-types angular",
    ]
    if style_nonce is not None:
        directives.append(f"report-uri {REPORTS_PATH}")
    return "; ".join(directives)
