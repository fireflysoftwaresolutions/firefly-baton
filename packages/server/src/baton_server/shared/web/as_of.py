"""Reads of state with their journal position, now or ``as_of`` a past moment (R51, ADR 0036), for every context.

A controller passes the ``as_of`` query parameter through :func:`parse_as_of` and runs its query inside
:meth:`StateReads.read`. The read runs in one ``REPEATABLE READ READ ONLY`` unit (the query handler's own
``@transactional`` joins it), so the state and the position it answers come from one snapshot:

- without ``as_of``, the unit reads the organization's head first and the query reads the present (``moment`` is
  ``None``); the answer carries ``Baton-Journal-Position: <head>``;
- with ``as_of``, the journal resolves the moment in that unit (a position, or a time that resolves to the greatest
  position committed at or before it; 422 ``as-of-in-future`` or ``as-of-before-retention`` otherwise) and the query
  reads the tracked tables as of it through the persistence layer's ``AsOfReader``; the answer carries
  ``Baton-Journal-Position: <position>`` and ``Baton-As-Of: <its commit time>``.

``ReadAt.headers()`` renders both headers. The query receives the resolved moment (the journal's ``AsOf``: position,
commit time and head) and passes it to its repositories' ``moment`` keyword; a repository that keeps no versions
refuses it.

``Baton-Min-Position`` (ADR 0038, D751) asks to read at least a position the client was given. Every replica reads
the one primary database and no cache holds a read older than a write, so a current read already stands at or after
any position the organization committed: :class:`ReadPositionFilter` keeps the header on the request, and the read
checks it against the head its unit saw. Past the head it answers 422 ``as-of-in-future``, as ``as_of`` does; a
malformed one 422 ``validation`` on ``/header/Baton-Min-Position``. With ``as_of`` the explicit past read wins and the
header is only checked for its form.

A read whose handler takes no ``as_of`` parameter does not answer a past moment, so :class:`ReadPositionFilter`
refuses a request that sends one with 422 ``validation`` on ``/query/as_of`` before the handler runs: a past question
never gets a present answer, and a read that records its access records nothing.

Example::

    found, at = await reads.read(principal, parse_as_of(as_of), lambda moment: ask(queries, GetTeam(..., moment)))
    return JSONResponse(team_body(found), headers=at.headers())
"""

from __future__ import annotations

import datetime as dt
import inspect
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import cache
from typing import Final, cast

from pyfly.container import component
from pyfly.container.ordering import HIGHEST_PRECEDENCE, order
from pyfly.context.request_context import RequestContext
from pyfly.data.transaction import Isolation, TransactionTemplate
from pyfly.web.filters import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match, Route

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.errors import BadRequest, ValidationFailed
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.persistence.positions import AsOfRefused
from baton_server.shared.web.problems import problem_response
from baton_server.shared.web.representation import rfc3339_moment

AS_OF_PARAMETER: Final = "as_of"
JOURNAL_POSITION_HEADER: Final = "Baton-Journal-Position"
AS_OF_HEADER: Final = "Baton-As-Of"
MIN_POSITION_HEADER: Final = "Baton-Min-Position"
MIN_POSITION_ATTRIBUTE: Final = "baton.min_position"
"""The request attribute that holds the ``Baton-Min-Position`` header as received."""
MIN_POSITION_ORDER: Final = HIGHEST_PRECEDENCE + 600

_POSITION = re.compile(r"^[1-9][0-9]{0,18}$")
_POSITION_MAX: Final = 2**63 - 1


def parse_as_of(value: str | None) -> int | dt.datetime | None:
    """The contract's ``AsOf``: a journal position (1 to 2^63 - 1) or an RFC 3339 time with its offset, read by
    ``rfc3339_moment`` as every client's time is (its moment in UTC); 422 ``validation`` on ``/query/as_of``
    otherwise, a moment outside the years 1 to 9999 in UTC included."""
    if value is None:
        return None
    if _POSITION.fullmatch(value):
        position = int(value)
        if position <= _POSITION_MAX:
            return position
    else:
        moment = rfc3339_moment(value)
        if moment is not None:
            return moment
    raise ValidationFailed(
        "as_of is a journal position or an RFC 3339 time with its offset.",
        errors=[(f"/query/{AS_OF_PARAMETER}", "a position or a time")],
    )


def parse_min_position(value: str | None) -> int | None:
    """The contract's ``MinPosition``: a journal position (1 to 2^63 - 1); 422 ``validation`` on
    ``/header/Baton-Min-Position`` otherwise."""
    if value is None:
        return None
    if _POSITION.fullmatch(value) and int(value) <= _POSITION_MAX:
        return int(value)
    raise ValidationFailed(
        "Baton-Min-Position is a journal position.", errors=[(f"/header/{MIN_POSITION_HEADER}", "a position")]
    )


def _min_position() -> int | None:
    request = RequestContext.current()
    return parse_min_position(request.get(MIN_POSITION_ATTRIBUTE) if request is not None else None)


_READS: Final = frozenset({"GET", "HEAD", "OPTIONS"})


@cache
def answers_as_of(route_name: str) -> bool:
    """Whether the handler a route is named after (``module.Class.method``, as pyfly names a controller's routes)
    takes the ``as_of`` parameter. The name comes from the application's own route table, and the handler is read
    from its loaded module only, never imported by name: a controller's module is loaded once its route exists. A
    route that names no loaded module's class and method is not a controller's (pyfly's own pages, a mounted
    application) and is left alone."""
    owner, _, method = route_name.rpartition(".")
    module, _, cls = owner.rpartition(".")
    handler = getattr(getattr(sys.modules.get(module), cls, None), method, None)
    if handler is None:
        return True
    return AS_OF_PARAMETER in inspect.signature(handler).parameters


def _route_name(request: Request) -> str | None:
    for route in request.app.routes:
        if isinstance(route, Route) and route.matches(request.scope)[0] is Match.FULL:
            return route.name
    return None


@component
@order(MIN_POSITION_ORDER)
class ReadPositionFilter(OncePerRequestFilter):
    """Keeps ``Baton-Min-Position`` on the request for the read that checks it, and refuses ``as_of`` where no past
    moment applies (after authentication, so a refused caller learns nothing of the journal): 422 on a read that does
    not answer it, and 400 ``as-of-on-write`` on a write, which then changes nothing (R51.8)."""

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        if AS_OF_PARAMETER in request.query_params:
            name = _route_name(request)
            if name is not None and not answers_as_of(name):
                if request.method not in _READS:
                    return problem_response(
                        BadRequest(
                            "A write changes the present; send it without as_of.", slug=ProblemType.AS_OF_ON_WRITE
                        )
                    )
                return problem_response(
                    ValidationFailed(
                        "This read does not answer as_of; read the present without it.",
                        errors=[(f"/query/{AS_OF_PARAMETER}", "not answered by this read")],
                    )
                )
        value = request.headers.get(MIN_POSITION_HEADER)
        context = RequestContext.current()
        if value is not None and context is not None:
            context.set(MIN_POSITION_ATTRIBUTE, value)
        return cast("Response", await call_next(request))


@dataclass(frozen=True, slots=True)
class ReadAt:
    """Where a read stands in the journal: the position it reflects and, for ``as_of``, that position's commit
    time."""

    position: int
    as_of: dt.datetime | None = None

    def headers(self) -> dict[str, str]:
        found = {JOURNAL_POSITION_HEADER: str(self.position)}
        if self.as_of is not None:
            found[AS_OF_HEADER] = format_time(self.as_of)
        return found


@component
class StateReads:
    def __init__(self, journal: Journal) -> None:
        self._journal = journal

    async def read[T](
        self,
        principal: Principal,
        as_of: int | dt.datetime | None,
        query: Callable[[AsOf | None], Awaitable[T]],
    ) -> tuple[T, ReadAt]:
        """Run ``query`` in one ``REPEATABLE READ READ ONLY`` unit with the moment it reads at (``None`` for now); a
        current read stands at least at the request's ``Baton-Min-Position``."""
        least = _min_position()

        async def unit() -> tuple[T, ReadAt]:
            if as_of is None:
                head = await self._journal.head(principal.org_id)
                if least is not None and least > head:
                    raise AsOfRefused(
                        f"Position {least} is past the journal's head ({head}).", slug=ProblemType.AS_OF_IN_FUTURE
                    )
                return await query(None), ReadAt(head)
            moment = await self._journal.resolve_as_of(principal.org_id, as_of)
            return await query(moment), ReadAt(moment.position, moment.committed_at)

        return await TransactionTemplate(isolation=Isolation.REPEATABLE_READ, read_only=True).execute(unit)
