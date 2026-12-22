"""getClaimsMap: the tree of claimed and recently touched paths of one source of a project (OQ-8, ADR 0046), now or
as of a past moment (ADR 0036), from the project's live path claims and the journal's paths; never from the files.

The reader must see the project (404 otherwise). The source is the one named, which must be bound to the project,
or the project's default (its only source, else its first git repository); a project with neither answers 422.
``under`` is a wire path (422 ``invalid-path``), compared with the project's path case. Who touched a node comes
from the last day and is resolved at read time, so a member erased since shows as a former member.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pyfly.container import service

from baton_protocol.paths import InvalidPathError, path_key, validate_wire_path
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import (
    ClaimFilter,
    ClaimHistory,
    ClaimReader,
    Projects,
    TouchedPaths,
)
from baton_server.coordination.application.views import ClaimView, ClaimViews, require_history
from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.coordination.domain.claims_map import (
    DEFAULT_DEPTH,
    RECENT,
    WINDOW,
    Key,
    MapNode,
    TouchedPath,
    build_map,
    cut_touched,
)
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import MAX_LIMIT, Cursor, PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import References

TOUCHED_LIMIT = 5000
"""The most journaled groups one page reads: past it the page ends at the last group read, and the next page goes on
from there; a folder with more groups than that shows the children read so far."""
_LIVE = (ClaimState.GRANTED, ClaimState.WAITING)


@dataclass(frozen=True, slots=True)
class MapRequest:
    project_id: uuid.UUID
    source_id: uuid.UUID | None = None
    under: str | None = None
    depth: int = DEFAULT_DEPTH
    page: PageRequest = field(default_factory=PageRequest)


@dataclass(frozen=True, slots=True)
class ClaimsMapView:
    project_id: uuid.UUID
    source_id: uuid.UUID
    root: str
    nodes: tuple[MapNode, ...]
    root_claims: tuple[Claim, ...]
    claims: Mapping[uuid.UUID, ClaimView]
    touched_by: Mapping[Key, Mapping[str, Any]]
    next_cursor: str | None


@service
class ClaimsMap:
    def __init__(
        self,
        reader: ClaimReader,
        projects: Projects,
        views: ClaimViews,
        references: References,
        clock: DatabaseClock,
        touched: TouchedPaths | None = None,
        history: ClaimHistory | None = None,
    ) -> None:
        self._reader = reader
        self._projects = projects
        self._views = views
        self._references = references
        self._clock = clock
        self._touched = touched
        self._history = history

    async def read(self, principal: Principal, request: MapRequest, *, moment: AsOf | None = None) -> ClaimsMapView:
        if not 1 <= request.depth <= 10:
            raise ValidationFailed("depth is 1 to 10.", errors=[("/query/depth", "out of range")])
        project_id = request.project_id
        if not principal.can_see_project(project_id) or await self._projects.role_of(principal, project_id) is None:
            raise NotFound("project")
        source_id = await self._source(principal, project_id, request.source_id)
        project = await self._projects.project(principal.org_id, project_id)
        case_sensitive = project.policy.case_sensitive if project is not None else False
        root_path, root = _root(request.under, case_sensitive=case_sensitive)
        now = moment.committed_at if moment is not None else await self._clock.now()
        claims = await self._claims(principal, project_id, source_id, moment)
        after = request.page.after.sort_key if request.page.after is not None else None
        read = await self._journaled(
            principal, project_id, source_id, root, request.depth, now, moment, after=str(after) if after else None
        )
        touched, cut = cut_touched(read, TOUCHED_LIMIT)
        page = build_map(
            root=root,
            depth=request.depth,
            claims=claims,
            touched=touched,
            now=now,
            after=str(after) if after is not None else None,
            limit=request.page.limit,
            cut_after=cut,
        )
        shown = [*(claim for node in page.nodes for claim in node.claims), *page.root_claims]
        on_page = list({claim.id: claim for claim in shown}.values())
        views = await self._views.views(principal, on_page, now=now, moment=moment)
        named = await self._who_may_be_named(principal, moment)
        attributions = [node.recent_by for node in page.nodes if node.recent_by is not None and named(node.recent_by)]
        book = await self._references.book(principal.org_id, attributions=attributions)
        touched_by = {
            node.key: book.attribution(node.recent_by, node.recent_at)
            for node in page.nodes
            if node.recent_by is not None and node.recent_at is not None and named(node.recent_by)
        }
        return ClaimsMapView(
            project_id=project_id,
            source_id=source_id,
            root=root_path,
            nodes=page.nodes,
            root_claims=page.root_claims,
            claims={view.claim.id: view for view in views},
            touched_by=touched_by,
            next_cursor=Cursor(page.next_after, None).encode() if page.next_after is not None else None,
        )

    async def _who_may_be_named(self, principal: Principal, moment: AsOf | None) -> Callable[[Attribution], bool]:
        """Who ``recently_touched_by`` may name: anyone in a read of the present or of the last 24 hours; in an older
        moment only the reader, since others' activity ended that long ago needs an admin or auditor with a reason,
        which this read does not take (D51, ADR 0036 rule 5)."""
        if moment is None or await self._clock.now() - moment.committed_at <= RECENT:
            return lambda _: True
        reader = principal.member_id
        return lambda attribution: reader is not None and attribution.member_id == reader

    async def _source(self, principal: Principal, project_id: uuid.UUID, named: uuid.UUID | None) -> uuid.UUID:
        if named is None:
            found = await self._projects.default_source(principal.org_id, project_id)
            if found is None:
                raise ValidationFailed(
                    "The project has several sources; name the one to map.",
                    errors=[("/query/source", "required")],
                )
            return found
        source = await self._projects.source(principal.org_id, named)
        if source is None or project_id not in source.project_ids:
            raise NotFound("source")
        return named

    async def _claims(
        self, principal: Principal, project_id: uuid.UUID, source_id: uuid.UUID, moment: AsOf | None
    ) -> list[Claim]:
        """Every held or waiting path claim of the source in the project, page by page."""
        claim_filter = ClaimFilter(project_id=project_id, source_id=source_id, kind=ResourceKind.PATH, states=_LIVE)
        found: list[Claim] = []
        page = PageRequest(MAX_LIMIT)
        while True:
            if moment is None:
                batch = await self._reader.list(principal.org_id, claim_filter, page)
            else:
                batch = await self._require_history().list(principal.org_id, claim_filter, page, moment=moment)
            found.extend(batch.items)
            if batch.next_cursor is None:
                return found
            page = PageRequest.of(MAX_LIMIT, batch.next_cursor)

    async def _journaled(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        root: Key,
        depth: int,
        now: dt.datetime,
        moment: AsOf | None,
        *,
        after: str | None,
    ) -> list[TouchedPath]:
        """The journaled paths of the page: the groups after the page's cursor, so a source with more folders than
        one read holds pages on past them."""
        if self._touched is None:
            raise RuntimeError("coordination was built without the journal's paths")
        return await self._touched.touched(
            principal.org_id,
            project_id,
            source_id,
            under_key="/".join(root),
            levels=depth + 1,
            since=now - WINDOW,
            until=moment.committed_at if moment is not None else None,
            recent_since=now - RECENT,
            limit=TOUCHED_LIMIT + 1,
            after_key=after,
        )

    def _require_history(self) -> ClaimHistory:
        return require_history(self._history)


def _root(under: str | None, *, case_sensitive: bool) -> tuple[str, Key]:
    if under is None or under == "":
        return "", ()
    try:
        validate_wire_path(under)
    except InvalidPathError as error:
        raise ValidationFailed(
            error.detail, errors=[("/query/under", error.reason)], slug=ProblemType.INVALID_PATH
        ) from error
    return under, path_key(under, case_sensitive=case_sensitive)
