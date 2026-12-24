"""The console on pyfly's filter chain (ADR 0018, ADR 0028): a ``OncePerRequestFilter`` that answers the console's
``GET`` and ``HEAD`` requests from the built folder, before the authentication filter.

pyfly's static mounts serve a folder under a non-root path with one ``Cache-Control`` for every file; the console
needs ``/``, a cache policy per file, the fallback to ``index.html`` for its routes, and the server's own paths left
to their routes, so it is a filter in front of the router rather than a mount behind it (a mount at ``/`` would also
answer a ``GET`` on a ``POST``-only route instead of its 405). The files are read as Starlette's ``StaticFiles``
reads them, which pyfly's mounts extend: nothing outside the folder, no symbolic link out of it, ``ETag`` and
``Last-Modified`` with 304 answers, ``HEAD`` and ranges.

The console's files are public, as every web application's code is, so they pass without credentials; the data the
console shows comes from the API, which keeps its own authentication. Every other request goes on down the chain
unchanged. The filters in front of this one add ``Referrer-Policy: no-referrer`` (baton's response policy) and
``X-Content-Type-Options: nosniff`` and ``X-Frame-Options: DENY`` (pyfly's security headers) to its answers too.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from pyfly.container import component
from pyfly.container.ordering import order
from pyfly.logging import get_logger
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.staticfiles import StaticFiles

from baton_server.configuration import BatonProperties
from baton_server.integration.console.site import (
    INDEX,
    NEVER_STORED,
    NONCE_PLACEHOLDER,
    cache_control,
    content_security_policy,
    inline_script_hashes,
    is_server_path,
    new_nonce,
    opens_as_page,
)
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.web.problems import problem_response
from baton_server.shared.web.security import AUTHENTICATION_ORDER, checked_request_id

# After the response policy and the CSRF check, before authentication.
CONSOLE_ORDER = AUTHENTICATION_ORDER - 25
READS = frozenset({"GET", "HEAD"})

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BuiltIndex:
    """``index.html`` as the build holds it now: its text and the hashes of its inline scripts."""

    key: tuple[int, int]
    html: str
    script_hashes: tuple[str, ...]


class ConsoleFiles(StaticFiles):
    """The built console's folder, with its cache policy, the fallback to ``index.html`` and its
    Content-Security-Policy."""

    def __init__(self, folder: Path) -> None:
        super().__init__(directory=folder, follow_symlink=False)
        self._index_read: BuiltIndex | None = None

    async def answer(self, request: Request) -> Response:
        """The file at the request's path, or ``index.html`` for a console route; ``NotFound`` for a missing asset."""
        path = self.get_path(request.scope)
        if Path(path).as_posix() == INDEX:
            return await self._index(request)
        try:
            response = await self.get_response(path, request.scope)
        except HTTPException:
            if not opens_as_page(request.url.path, request.headers.get("accept", "")):
                raise NotFound("file") from None
            return await self._index(request)
        response.headers["Cache-Control"] = cache_control(Path(path).as_posix())
        response.headers["Content-Security-Policy"] = await self.policy()
        return response

    async def policy(self) -> str:
        """The enforced policy of the current ``index.html``, worked out again when a rebuild changed the file."""
        built = await self._built()
        return content_security_policy(built.script_hashes if built is not None else ())

    async def _built(self) -> BuiltIndex | None:
        """The current ``index.html``, read again only when a rebuild changed the file; None without one."""
        full_path, found = await asyncio.to_thread(self.lookup_path, INDEX)
        if found is None:
            return None
        key = (found.st_mtime_ns, found.st_size)
        if self._index_read is None or self._index_read.key != key:
            html = await asyncio.to_thread(Path(full_path).read_text, encoding="utf-8")
            self._index_read = BuiltIndex(key, html, inline_script_hashes(html))
        return self._index_read

    async def _index(self, request: Request) -> Response:
        """``index.html`` with a nonce of its own: in the page in place of ``NONCE_PLACEHOLDER`` and in the stricter
        style policy, sent as ``Content-Security-Policy-Report-Only`` (the style trial, D237); never stored."""
        built = await self._built()
        if built is None:
            raise NotFound("file")
        nonce = new_nonce()
        page = built.html.replace(NONCE_PLACEHOLDER, nonce).encode()
        response = Response(page if request.method != "HEAD" else b"", media_type="text/html")
        response.headers["Content-Length"] = str(len(page))
        response.headers["Cache-Control"] = NEVER_STORED
        response.headers["Content-Security-Policy"] = content_security_policy(built.script_hashes)
        response.headers["Content-Security-Policy-Report-Only"] = content_security_policy(
            built.script_hashes, style_nonce=nonce
        )
        return response


@component
@order(CONSOLE_ORDER)
class ConsoleFilter(OncePerRequestFilter):
    """Serves the console under ``/`` when ``baton.console.dir`` names a build; passes every request on otherwise."""

    def __init__(self, properties: BatonProperties) -> None:
        folder = properties.console_dir
        self._files = ConsoleFiles(folder) if folder is not None else None
        if folder is not None:
            _log.info("console_served", folder=str(folder))

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        if self._files is None or request.method not in READS or is_server_path(request.url.path):
            return cast("Response", await call_next(request))
        try:
            return await self._files.answer(request)
        except NotFound as missing:
            checked_request_id(request)
            return problem_response(missing)
