"""Coordination's command and query handlers on pyfly's buses.

Each handler is one unit of work: commands in READ COMMITTED (the command gateway retries a serialization failure,
a deadlock or a lock timeout around the whole unit, and the claim procedures take their own advisory locks inside
it), queries read-only. The procedures live in ``ClaimService``; a handler resolves the request's references,
sends it on, and answers the views of ``ClaimViews``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import replace

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_protocol.paths import InvalidPathError, InvalidPatternError, covers, keys_overlap, parse_pattern, path_key
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.claims_map import ClaimsMap, ClaimsMapView
from baton_server.coordination.application.commands import (
    BlockingClaims,
    BreakClaim,
    CheckAndClaim,
    CheckPaths,
    CheckSpec,
    CountSessionClaims,
    GetClaim,
    GetClaimQueue,
    GetClaimsMap,
    ListClaims,
    MemberHasClaims,
    ReleaseClaim,
    RenewClaim,
    RequestClaim,
    WaitingBehind,
    WithdrawClaim,
)
from baton_server.coordination.application.ports import ClaimFilter, ClaimHistory, ClaimReader, Items, Projects
from baton_server.coordination.application.views import (
    CheckView,
    ClaimView,
    ClaimViews,
    OutcomeView,
    WaitingQueue,
    require_history,
)
from baton_server.coordination.application.visibility import readable, readable_projects
from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.principal import Principal


async def _visible(projects: Projects, principal: Principal, claim: Claim) -> bool:
    if claim.project_id is None:
        return True
    return (
        principal.can_see_project(claim.project_id) and await projects.role_of(principal, claim.project_id) is not None
    )


async def _resolved(
    projects: Projects, items: Items, principal: Principal, spec: ClaimSpec, human_id: str | None
) -> ClaimSpec:
    """A request's source from its project's single binding, and its work item from the item's human id."""
    if spec.kind is ResourceKind.PATH and spec.source_id is None and spec.project_id is not None:
        source = await projects.single_source(principal.org_id, spec.project_id)
        if source is None:
            raise ValidationFailed(
                "The project has no single source; name the source.", errors=[("/resource/source", "required")]
            )
        spec = replace(spec, source_id=source)
    if spec.kind is ResourceKind.ITEM and human_id is not None:
        found = (await items.ids(principal.org_id, [human_id])).get(human_id)
        if found is None:
            raise NotFound("item")
        spec = replace(spec, item_id=found)
    return spec


@command_handler
@service
class RequestClaimHandler(CommandHandler[RequestClaim, OutcomeView]):
    def __init__(self, claims: ClaimService, views: ClaimViews, projects: Projects, items: Items) -> None:
        super().__init__()
        self._claims = claims
        self._views = views
        self._projects = projects
        self._items = items

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RequestClaim) -> OutcomeView:
        spec = await _resolved(self._projects, self._items, command.principal, command.spec, command.item_human_id)
        result = await self._claims.request(command.principal, spec)
        return await self._views.outcome(command.principal, result)


@command_handler
@service
class RenewClaimHandler(CommandHandler[RenewClaim, ClaimView]):
    def __init__(self, claims: ClaimService, views: ClaimViews) -> None:
        super().__init__()
        self._claims = claims
        self._views = views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RenewClaim) -> ClaimView:
        claim, _ = await self._claims.renew(command.principal, command.claim_id, command.fencing_token)
        return await self._views.view(command.principal, claim)


@command_handler
@service
class ReleaseClaimHandler(CommandHandler[ReleaseClaim, ClaimView]):
    def __init__(self, claims: ClaimService, views: ClaimViews) -> None:
        super().__init__()
        self._claims = claims
        self._views = views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ReleaseClaim) -> ClaimView:
        claim = await self._claims.release(command.principal, command.claim_id, command.fencing_token)
        return await self._views.view(command.principal, claim)


@command_handler
@service
class WithdrawClaimHandler(CommandHandler[WithdrawClaim, ClaimView]):
    def __init__(self, claims: ClaimService, views: ClaimViews) -> None:
        super().__init__()
        self._claims = claims
        self._views = views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: WithdrawClaim) -> ClaimView:
        claim = await self._claims.withdraw(command.principal, command.claim_id)
        return await self._views.view(command.principal, claim)


@command_handler
@service
class BreakClaimHandler(CommandHandler[BreakClaim, ClaimView]):
    def __init__(self, claims: ClaimService, views: ClaimViews) -> None:
        super().__init__()
        self._claims = claims
        self._views = views

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: BreakClaim) -> ClaimView:
        claim = await self._claims.break_claim(
            command.principal, command.claim_id, reason=command.reason, confirm_active=command.confirm_active
        )
        return await self._views.view(command.principal, claim)


class _Checks:
    def __init__(self, claims: ClaimService, views: ClaimViews, projects: Projects) -> None:
        self._claims = claims
        self._views = views
        self._projects = projects

    async def check(self, principal: Principal, check: CheckSpec, *, auto_claim: bool) -> CheckView:
        principal = await self._claims.in_session(principal, check.session_id)
        if check.project_id is not None and not await self._may_see(principal, check.project_id):
            raise NotFound("project")  # a hidden project answers as a missing one (R1.5, R2.9)
        source = check.source_id
        if source is None and check.project_id is not None and check.paths:
            source = await self._projects.single_source(principal.org_id, check.project_id)
            if source is None:
                raise ValidationFailed(
                    "The project has no single source; name the source.", errors=[("/source", "required")]
                )
        result = await self._claims.check(
            principal,
            source_id=source,
            branch=check.branch,
            paths=check.paths,
            mode=check.mode,
            held_tokens=check.held_tokens,
            auto_claim=auto_claim,
            reason=check.reason,
            resources=check.resources,
            own_branch=check.own_branch,
        )
        return await self._views.check(principal, result)

    async def _may_see(self, principal: Principal, project_id: uuid.UUID) -> bool:
        """Whether the caller may see the project the check names: it exists and the caller holds a role on it."""
        return principal.can_see_project(project_id) and await self._projects.role_of(principal, project_id) is not None


@query_handler
@service
class CheckPathsHandler(QueryHandler[CheckPaths, CheckView]):
    def __init__(self, claims: ClaimService, views: ClaimViews, projects: Projects) -> None:
        super().__init__()
        self._checks = _Checks(claims, views, projects)

    @transactional(read_only=True)
    async def do_handle(self, query: CheckPaths) -> CheckView:
        return await self._checks.check(query.principal, query.check, auto_claim=False)


@command_handler
@service
class CheckAndClaimHandler(CommandHandler[CheckAndClaim, CheckView]):
    def __init__(self, claims: ClaimService, views: ClaimViews, projects: Projects) -> None:
        super().__init__()
        self._checks = _Checks(claims, views, projects)

    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CheckAndClaim) -> CheckView:
        return await self._checks.check(command.principal, command.check, auto_claim=True)


@query_handler
@service
class GetClaimHandler(QueryHandler[GetClaim, ClaimView]):
    def __init__(
        self, reader: ClaimReader, views: ClaimViews, projects: Projects, history: ClaimHistory | None = None
    ) -> None:
        super().__init__()
        self._reader = reader
        self._views = views
        self._projects = projects
        self._history = history

    @transactional(read_only=True)
    async def do_handle(self, query: GetClaim) -> ClaimView:
        claim = await _claim(self._reader, self._history, self._projects, query.principal, query.claim_id, query.moment)
        return await self._views.view(query.principal, claim, moment=query.moment)


async def _claim(
    reader: ClaimReader,
    history: ClaimHistory | None,
    projects: Projects,
    principal: Principal,
    claim_id: uuid.UUID,
    moment: AsOf | None,
) -> Claim:
    """The claim the reader may see, now or as of ``moment`` (404 ``did_not_exist_as_of`` when it did not exist
    then, R51)."""
    if moment is None:
        claim = await reader.get(principal.org_id, claim_id)
    else:
        claim = await require_history(history).get(principal.org_id, claim_id, moment=moment)
    if claim is not None and not await _visible(projects, principal, claim):
        raise NotFound("claim")
    if claim is None:
        current = await reader.get(principal.org_id, claim_id) if moment is not None else None
        if moment is not None and current is not None and await _visible(projects, principal, current):
            raise NotFound.did_not_exist("claim", moment.committed_at)  # only to a reader who may see it now
        raise NotFound("claim")
    return claim


@query_handler
@service
class CountSessionClaimsHandler(QueryHandler[CountSessionClaims, dict[uuid.UUID, int]]):
    def __init__(self, reader: ClaimReader) -> None:
        super().__init__()
        self._reader = reader

    @transactional(read_only=True)
    async def do_handle(self, query: CountSessionClaims) -> dict[uuid.UUID, int]:
        wanted = list(dict.fromkeys(query.session_ids))
        found = await self._reader.live_counts_of_sessions(query.principal.org_id, wanted)
        return {session: found.get(session, 0) for session in wanted}


@query_handler
@service
class MemberHasClaimsHandler(QueryHandler[MemberHasClaims, bool]):
    def __init__(self, reader: ClaimReader) -> None:
        super().__init__()
        self._reader = reader

    @transactional(read_only=True)
    async def do_handle(self, query: MemberHasClaims) -> bool:
        member = query.principal.member_id
        return member is not None and await self._reader.any_of_member(query.principal.org_id, member)


@query_handler
@service
class GetClaimQueueHandler(QueryHandler[GetClaimQueue, list[ClaimView]]):
    def __init__(
        self, reader: ClaimReader, views: ClaimViews, projects: Projects, history: ClaimHistory | None = None
    ) -> None:
        super().__init__()
        self._reader = reader
        self._views = views
        self._projects = projects
        self._history = history

    @transactional(read_only=True)
    async def do_handle(self, query: GetClaimQueue) -> list[ClaimView]:
        org_id, moment = query.principal.org_id, query.moment
        claim = await _claim(self._reader, self._history, self._projects, query.principal, query.claim_id, moment)
        if moment is None:
            queue = await self._reader.queue(org_id, claim)
        else:
            queue = await require_history(self._history).queue(org_id, claim, moment=moment)
        waiting = [waiter for waiter in queue if waiter.id != claim.id and waiter.overlaps(claim)]
        waiting = readable(waiting, await readable_projects(self._projects, query.principal, waiting, shown=[claim]))
        waiting.sort(key=lambda waiter: (waiter.queued_at or waiter.requested_at, waiter.id))
        return await self._views.views(query.principal, waiting, moment=moment)


@query_handler
@service
class ListClaimsHandler(QueryHandler[ListClaims, Page[ClaimView]]):
    def __init__(
        self, reader: ClaimReader, views: ClaimViews, projects: Projects, history: ClaimHistory | None = None
    ) -> None:
        super().__init__()
        self._reader = reader
        self._views = views
        self._projects = projects
        self._history = history

    @transactional(read_only=True)
    async def do_handle(self, query: ListClaims) -> Page[ClaimView]:
        principal, wanted = query.principal, query.query
        if wanted.project_id is not None and not await _visible_project(self._projects, principal, wanted.project_id):
            raise NotFound("project")
        claim_filter = ClaimFilter(
            project_id=wanted.project_id,
            session_id=wanted.holder_session_id,
            member_id=principal.member_id if wanted.holder_me else wanted.holder_member_id,
            kind=wanted.kind,
            states=wanted.states or tuple(ClaimState),
            source_id=wanted.source_id,
            # in the read, so the page's cursor never carries the time and id of a claim the reader may not see
            visible_projects=await self._projects.visible_projects(principal),
        )
        if query.moment is None:
            page = await self._reader.list(principal.org_id, claim_filter, wanted.page)
        else:
            history = require_history(self._history)
            page = await history.list(principal.org_id, claim_filter, wanted.page, moment=query.moment)
        kept = [claim for claim in page.items if _matches(claim, wanted.covers, wanted.overlaps)]
        return Page(await self._views.views(principal, kept, moment=query.moment), page.next_cursor)


@query_handler
@service
class WaitingBehindHandler(QueryHandler[WaitingBehind, dict[uuid.UUID, list[ClaimView]]]):
    def __init__(self, views: ClaimViews) -> None:
        super().__init__()
        self._views = views

    @transactional(read_only=True)
    async def do_handle(self, query: WaitingBehind) -> dict[uuid.UUID, list[ClaimView]]:
        """One read of the waiting claims of the held claims' scopes, each scope indexed once (``WaitingQueue``)."""
        held = [claim for claim in query.claims if claim.state is ClaimState.GRANTED]
        queues = {
            scope: WaitingQueue(queue)
            for scope, queue in (await self._views.readable_queues(query.principal, held)).items()
        }
        behind: dict[uuid.UUID, list[Claim]] = {}
        for claim in held:
            queue = queues.get(claim.scope)
            found = [waiter for waiter in queue.overlapping(claim) if waiter.conflicts_with(claim)] if queue else []
            if found:
                behind[claim.id] = found
        waiters = list({waiter.id: waiter for found in behind.values() for waiter in found}.values())
        views = {view.claim.id: view for view in await self._views.views(query.principal, waiters)}
        return {claim_id: [views[waiter.id] for waiter in found] for claim_id, found in behind.items()}


GRANTED_PER_SCOPE = 200
"""The granted claims ``BlockingClaims`` reads per scope: the status tool's answers name far fewer."""
GRANTED_READ_LIMIT = 2000
"""The most granted claims one ``BlockingClaims`` reads, over every scope its waiting claims are in."""


@query_handler
@service
class BlockingClaimsHandler(QueryHandler[BlockingClaims, dict[uuid.UUID, list[ClaimView]]]):
    def __init__(self, views: ClaimViews, reader: ClaimReader) -> None:
        super().__init__()
        self._views = views
        self._reader = reader

    @transactional(read_only=True)
    async def do_handle(self, query: BlockingClaims) -> dict[uuid.UUID, list[ClaimView]]:
        """The granted claims of each scope the waiting claims are in, page by page in grant order, until each
        waiting claim of the scope has a blocker or the scope ends; ``GRANTED_READ_LIMIT`` claims in all."""
        waiting = [claim for claim in query.claims if claim.state is ClaimState.WAITING]
        kept: list[Claim] = []
        budget = GRANTED_READ_LIMIT
        for scope in sorted({claim.scope for claim in waiting}):
            unblocked = [claim for claim in waiting if claim.scope == scope]
            after: tuple[dt.datetime, uuid.UUID] | None = None
            while unblocked and budget > 0:
                limit = min(GRANTED_PER_SCOPE, budget)
                page = await self._reader.granted_in_scope(query.principal.org_id, scope, limit=limit, after=after)
                budget -= len(page)
                found = readable(page, await self._views.readable_projects(query.principal, page))
                kept += found
                unblocked = [c for c in unblocked if not any(o.id != c.id and c.conflicts_with(o) for o in found)]
                if len(page) < limit:
                    break
                last = page[-1]
                after = (last.granted_at or last.requested_at, last.id)
        blocked: dict[uuid.UUID, list[Claim]] = {}
        for claim in waiting:
            found = [o for o in kept if o.scope == claim.scope and o.id != claim.id and claim.conflicts_with(o)]
            if found:
                blocked[claim.id] = found
        blockers = list({other.id: other for found in blocked.values() for other in found}.values())
        views = {view.claim.id: view for view in await self._views.views(query.principal, blockers)}
        return {claim_id: [views[other.id] for other in found] for claim_id, found in blocked.items()}


@query_handler
@service
class GetClaimsMapHandler(QueryHandler[GetClaimsMap, ClaimsMapView]):
    def __init__(self, claims_map: ClaimsMap) -> None:
        super().__init__()
        self._map = claims_map

    @transactional(read_only=True)
    async def do_handle(self, query: GetClaimsMap) -> ClaimsMapView:
        return await self._map.read(query.principal, query.request, moment=query.moment)


async def _visible_project(projects: Projects, principal: Principal, project_id: uuid.UUID) -> bool:
    return principal.can_see_project(project_id) and await projects.role_of(principal, project_id) is not None


def _matches(claim: Claim, covering: str | None, overlapping: str | None) -> bool:
    """listClaims' ``covers`` (a path) and ``overlaps`` (a pattern) on the patterns of path claims."""
    if covering is None and overlapping is None:
        return True
    if claim.kind is not ResourceKind.PATH:
        return False
    try:
        if covering is not None:
            key = path_key(covering)
            if not any(covers(pattern.key, key) for pattern in claim.patterns):
                return False
        if overlapping is not None:
            other = parse_pattern(overlapping)
            if not any(keys_overlap(pattern.key, other.key) for pattern in claim.patterns):
                return False
    except (InvalidPathError, InvalidPatternError) as error:
        raise ValidationFailed(error.detail, errors=[("/query", error.reason)], slug=ProblemType(error.slug)) from error
    return True
