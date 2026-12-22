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
from starlette.types import Scope

from baton_server.configuration import BatonProperties
from baton_server.integration.console.site import (
    INDEX,
    REVALIDATE,
    cache_control,
    content_security_policy,
    inline_script_hashes,
    is_server_path,
    opens_as_page,
)
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.web.problems import problem_response
from baton_server.shared.web.security import AUTHENTICATION_ORDER, checked_request_id

# After the response policy and the CSRF check, before authentication.
CONSOLE_ORDER = AUTHENTICATION_ORDER - 25
READS = frozenset({"GET", "HEAD"})

_log = get_logger(__name__)


class ConsoleFiles(StaticFiles):
    """The built console's folder, with its cache policy, the fallback to ``index.html`` and its
    Content-Security-Policy."""

    def __init__(self, folder: Path) -> None:
        super().__init__(directory=folder, follow_symlink=False)
        self._policy: tuple[tuple[int, int], str] | None = None

    async def answer(self, request: Request) -> Response:
        """The file at the request's path, or ``index.html`` for a console route; ``NotFound`` for a missing asset."""
        path = self.get_path(request.scope)
        try:
            response = await self.get_response(path, request.scope)
            cache = cache_control(Path(path).as_posix())
        except HTTPException:
            if not opens_as_page(request.url.path, request.headers.get("accept", "")):
                raise NotFound("file") from None
            response = await self._index(request.scope)
            cache = REVALIDATE
        response.headers["Cache-Control"] = cache
        response.headers["Content-Security-Policy"] = await self.policy()
        return response

    async def policy(self) -> str:
        """The policy of the current ``index.html``, worked out again when a rebuild changed the file."""
        full_path, found = await asyncio.to_thread(self.lookup_path, INDEX)
        if found is None:
            return content_security_policy(())
        key = (found.st_mtime_ns, found.st_size)
        if self._policy is None or self._policy[0] != key:
            html = await asyncio.to_thread(Path(full_path).read_text, encoding="utf-8")
            self._policy = (key, content_security_policy(inline_script_hashes(html)))
        return self._policy[1]

    async def _index(self, scope: Scope) -> Response:
        full_path, found = await asyncio.to_thread(self.lookup_path, INDEX)
        if found is None:
            raise NotFound("file")
        return self.file_response(full_path, found, scope)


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
