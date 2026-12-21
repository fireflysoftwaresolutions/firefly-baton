"""Claim use cases: the procedures P1 to P13 of docs/architecture/claims.md on open claim scopes.

Every procedure that changes a granted or waiting claim opens its scopes first (``ClaimScopes.open``: the advisory
locks in ascending key order, then the decision time), clears due claims of its candidates (P7) and promotes
waiters (P8) before it decides, appends one journal entry per fact, and publishes holder notices as facts.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field

from baton_protocol.paths import (
    InvalidPathError,
    InvalidPatternError,
    InvalidResourceError,
    ancestor_keys,
    normalize_document_uri,
    parse_pattern,
    path_key,
    validate_named_resource,
    validate_wire_path,
)
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import (
    ClaimReader,
    ClaimScope,
    ClaimScopes,
    PathProject,
    Projects,
    SessionLeases,
)
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimPattern,
    ClaimState,
    Holder,
    LeaseClass,
    Mode,
    ResourceKind,
)
from baton_server.coordination.domain.events import HolderNotice, ItemLockExpired
from baton_server.coordination.domain.policy import (
    BREAK_REASON,
    DEFAULT_WAIT,
    MAX_PATHS_PER_CHECK,
    MAX_PATTERNS,
    MAX_WAIT,
    MIN_WAIT,
    CoordinationPolicy,
    Enforcement,
)
from baton_server.coordination.domain.scope import (
    Outcome,
    PathAnswer,
    PathCheck,
    RequestDecision,
    check_path,
    decide_request,
    due,
    lease_class_of,
    promotions,
    scope_of,
)
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, DomainError, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, PathMention, TextField
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import OrgRole, Principal, ProjectRole, Scope

SESSION_END_BATCH = 50


@dataclass(frozen=True, slots=True)
class ClaimSpec:
    """A claim request as the API, MCP, hooks and git hooks give it (P1 input)."""

    kind: ResourceKind
    mode: Mode = Mode.EXCLUSIVE
    source_id: uuid.UUID | None = None
    patterns: tuple[str, ...] = ()
    branch_scope: str = "**"
    doc_uri: str | None = None
    named_kind: str | None = None
    named_name: str | None = None
    item_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    reason: str | None = None
    wait: bool = False
    wait_time: dt.timedelta | None = None
    auto: bool = False
    created_via: str = "api"
    linked_branch: str | None = None


@dataclass(frozen=True, slots=True)
class ClaimResult:
    outcome: Outcome
    claim: Claim
    conflicts: tuple[Claim, ...] = ()
    listed: tuple[Claim, ...] = ()
    position: int | None = None
    decided_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class HeldToken:
    claim_id: uuid.UUID
    fencing_token: int


@dataclass(frozen=True, slots=True)
class LostToken:
    claim_id: uuid.UUID
    reason: str
    successor: Claim | None


@dataclass(frozen=True, slots=True)
class CheckResult:
    paths: tuple[PathCheck, ...]
    lost: tuple[LostToken, ...] = ()
    claimed: tuple[ClaimResult, ...] = ()
    checked_at: dt.datetime | None = None


@dataclass(slots=True)
class _Work:
    """What one transaction did in its scopes: facts to journal per chain, notices to publish."""

    org_id: uuid.UUID
    events: dict[uuid.UUID | None, list[DomainEvent]] = field(default_factory=dict[uuid.UUID | None, list[DomainEvent]])
    notices: list[object] = field(default_factory=list[object])

    def add(self, project_id: uuid.UUID | None, event: DomainEvent) -> None:
        self.events.setdefault(project_id, []).append(event)


class ClaimService:
    def __init__(
        self,
        scopes: ClaimScopes,
        reader: ClaimReader,
        leases: SessionLeases,
        projects: Projects,
        journal: Journal,
        facts: FactBus,
        clock: DatabaseClock,
    ) -> None:
        self._scopes = scopes
        self._reader = reader
        self._leases = leases
        self._projects = projects
        self._journal = journal
        self._facts = facts
        self._clock = clock

    # -- shared steps
    async def _flush(self, work: _Work, attribution: Attribution) -> None:
        for project_id, events in work.events.items():
            chain = ChainRef.project(project_id) if project_id is not None else ChainRef.organization(work.org_id)
            await self._journal.record(work.org_id, chain, events, attribution, project_id=project_id)
        for notice in work.notices:
            await self._facts.publish(notice)

    async def policy_for(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> CoordinationPolicy:
        return await self._policy(org_id, project_id)

    async def _policy(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> CoordinationPolicy:
        if project_id is None:
            return CoordinationPolicy()
        project = await self._projects.project(org_id, project_id)
        return project.policy if project is not None else CoordinationPolicy()

    async def _clear_and_promote(self, scope: ClaimScope, candidates: list[Claim], work: _Work) -> None:
        """P3 of P1, P7 and P8: expire what is due (conditionally), then grant waiters in order."""
        now = scope.decided_at
        for claim, reason in due(candidates, now):
            work.add(claim.project_id, claim.expire(now=now, reason=reason))
            await scope.update(claim)
            work.notices.append(
                HolderNotice(
                    work.org_id, claim.holder.session_id, claim.holder.member_id, claim.id, "expired", claim.project_id
                )
            )
            if claim.kind is ResourceKind.ITEM and claim.item_id is not None and claim.holder.member_id is not None:
                work.notices.append(ItemLockExpired(work.org_id, claim.item_id, claim.id, claim.holder.member_id))
        await self._promote(scope, candidates, work)

    async def _promote(self, scope: ClaimScope, candidates: list[Claim], work: _Work) -> None:
        now = scope.decided_at
        for waiter in promotions(candidates, now):
            policy = await self._policy(work.org_id, waiter.project_id)
            token = await scope.next_fencing_token()
            work.add(
                waiter.project_id,
                waiter.grant(token=token, now=now, max_hold=policy.max_hold, lock_time=policy.lock_time, via="queue"),
            )
            await scope.update(waiter)
            if waiter.lease_class is LeaseClass.SESSION and waiter.holder.session_id is not None:
                await self._extend(work.org_id, waiter.holder.session_id, policy.lease_time, now, candidates)
            work.notices.append(
                HolderNotice(
                    work.org_id,
                    waiter.holder.session_id,
                    waiter.holder.member_id,
                    waiter.id,
                    "granted_from_queue",
                    waiter.project_id,
                )
            )

    async def _extend(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        lease_time: dt.timedelta,
        now: dt.datetime,
        claims: Sequence[Claim],
    ) -> dt.datetime:
        """Extend a session's lease and carry the new end into the claims this transaction still decides with, so
        a claim granted a moment ago (a promoted waiter) is live for the decisions that follow it."""
        lease_end = await self._leases.extend(org_id, session_id, lease_time, now)
        for claim in claims:
            if claim.lease_class is LeaseClass.SESSION and claim.holder.session_id == session_id:
                claim.session_lease_end = lease_end
        return lease_end

    async def _open_one(self, org_id: uuid.UUID, scope: str) -> ClaimScope:
        return (await self._scopes.open(org_id, [scope]))[scope]

    async def _locked_claim(self, principal: Principal, claim_id: uuid.UUID) -> tuple[ClaimScope, Claim, list[Claim]]:
        found = await self._reader.get(principal.org_id, claim_id)
        if found is None or not await self._visible(principal, found):
            raise NotFound("claim")
        scope = await self._open_one(principal.org_id, found.scope)
        candidates = await scope.candidates()
        current = next((claim for claim in candidates if claim.id == claim_id), None)
        if current is None:
            current = await self._reader.get(principal.org_id, claim_id)
            if current is None:
                raise NotFound("claim")
        return scope, current, candidates

    async def _visible(self, principal: Principal, claim: Claim) -> bool:
        if claim.project_id is None:
            return True
        return (
            principal.can_see_project(claim.project_id)
            and await self._projects.role_of(principal, claim.project_id) is not None
        )

    def _token_rejected(self, principal: Principal, claim: Claim, presented: int, operation: str) -> DomainError:
        """409 ``claim-no-longer-held``, and ``claim.token_rejected`` journaled after the rollback (R4.8)."""
        error = Conflict(
            ProblemType.CLAIM_NO_LONGER_HELD,
            "The claim is no longer held with this token.",
            extensions={"claim_state": claim.state.value, "successor_claim": claim.successor_claim_id},
        )
        event = claim.event(
            "claim.token_rejected",
            {"presented_token": presented, "current_state": claim.state.value, "operation": operation},
        )

        async def record() -> None:
            await self._journal.record(
                principal.org_id,
                ChainRef.project(claim.project_id) if claim.project_id else ChainRef.organization(principal.org_id),
                [event],
                principal.attribution(),
                project_id=claim.project_id,
            )

        return error.recording(record)

    # -- P1
    async def build(self, principal: Principal, spec: ClaimSpec) -> tuple[Claim, PathProject | None]:
        """P1 step 1: validate and normalize outside the transaction."""
        holder = Holder(principal.session_id, principal.member_id, principal.service_account_id, principal.lane_id)
        lease_class = lease_class_of(spec.kind)
        if lease_class is LeaseClass.SESSION and principal.session_id is None:
            raise ValidationFailed("A claim is held by a session; start one first.", slug=ProblemType.SESSION_REQUIRED)
        if lease_class is LeaseClass.MEMBER and principal.member_id is None:
            raise Forbidden("A work item lock is held by a member.")
        if not principal.has_scope(Scope.CLAIMS) and not principal.has_scope(Scope.WORK):
            raise Forbidden("The claims scope is required.")
        now = await self._clock.now()
        claim = Claim(
            org_id=principal.org_id,
            id=uuid7(),
            kind=spec.kind,
            scope="",
            lease_class=lease_class,
            holder=holder,
            mode=spec.mode,
            state=ClaimState.WAITING,
            requested_at=now,
            project_id=spec.project_id,
            auto=spec.auto,
            created_via=spec.created_via,
            linked_branch=spec.linked_branch,
            reason=TextField("reason", spec.reason, principal.member_id) if spec.reason else None,
        )
        project: PathProject | None = None
        if spec.kind is ResourceKind.PATH:
            if spec.source_id is None or not spec.patterns:
                raise ValidationFailed(
                    "A path claim names a source and 1 to 100 patterns.", errors=[("/patterns", "empty")]
                )
            if len(spec.patterns) > MAX_PATTERNS:
                raise ValidationFailed("At most 100 patterns per claim.", slug=ProblemType.TOO_MANY_PATTERNS)
            first = spec.patterns[0]
            try:
                probe = parse_pattern(first)
            except InvalidPatternError as error:
                raise ValidationFailed(
                    error.detail, errors=[("/patterns/0", error.reason)], slug=ProblemType.INVALID_PATTERN
                ) from error
            project = await self._projects.project_of_path(principal.org_id, spec.source_id, probe.prefix_key or first)
            if project is None:
                raise ValidationFailed("The source is bound to no project.", errors=[("/source", "unknown")])
            policy = project.policy
            exempt = policy.exempt()
            patterns: list[ClaimPattern] = []
            for index, text in enumerate(spec.patterns):
                try:
                    pattern = parse_pattern(text, case_sensitive=policy.case_sensitive)
                except InvalidPatternError as error:
                    raise ValidationFailed(
                        error.detail, errors=[(f"/patterns/{index}", error.reason)], slug=ProblemType.INVALID_PATTERN
                    ) from error
                exempt_exact = pattern.is_literal and any(p.covers_path(pattern.key[:-1]) for p in exempt)
                if spec.auto and exempt_exact:
                    raise ValidationFailed(
                        "An exempt path is never claimed automatically.", errors=[(f"/patterns/{index}", "exempt")]
                    )
                patterns.append(ClaimPattern(pattern, exempt_exact=exempt_exact))
            try:
                branch = parse_pattern(spec.branch_scope, case_sensitive=policy.case_sensitive, branch=True)
            except InvalidPatternError as error:
                raise ValidationFailed(
                    error.detail, errors=[("/branches", error.reason)], slug=ProblemType.INVALID_PATTERN
                ) from error
            claim.source_id = spec.source_id
            claim.patterns = tuple(patterns)
            claim.branch_scope = branch
            claim.project_id = project.project_id
            if project.archived:
                raise Forbidden("The project is archived.", slug=ProblemType.ARCHIVED_PROJECT)
            if policy.enforcement is Enforcement.ENFORCE and any(p.pattern.root_like for p in patterns):
                role = await self._projects.role_of(principal, project.project_id)
                if role is not ProjectRole.MAINTAINER and principal.org_role is not OrgRole.ADMIN:
                    raise Forbidden(
                        "A root pattern needs a maintainer in this project.",
                        slug=ProblemType.ROOT_CLAIM_NEEDS_MAINTAINER,
                    )
        elif spec.kind is ResourceKind.DOC:
            try:
                claim.doc_uri = normalize_document_uri(spec.doc_uri or "")
            except InvalidResourceError as error:
                raise ValidationFailed(error.detail, errors=[("/resource/uri", error.reason)]) from error
        elif spec.kind is ResourceKind.NAMED:
            try:
                claim.named_key = validate_named_resource(spec.named_kind or "", spec.named_name or "")
            except InvalidResourceError as error:
                raise ValidationFailed(error.detail, errors=[("/resource/name", error.reason)]) from error
        elif spec.kind is ResourceKind.ITEM:
            if spec.item_id is None:
                raise ValidationFailed("An item lock names its item.", errors=[("/resource/item", "missing")])
            claim.item_id = spec.item_id
            claim.mode = Mode.EXCLUSIVE
        else:
            if spec.activity_id is None:
                raise ValidationFailed(
                    "An activity claim names its activity.", errors=[("/resource/activity", "missing")]
                )
            claim.activity_id = spec.activity_id
        if claim.project_id is not None:
            if (
                not principal.can_see_project(claim.project_id)
                or await self._projects.role_of(principal, claim.project_id) is None
            ):
                raise NotFound("project")
            if project is None:
                project = await self._projects.project(principal.org_id, claim.project_id)
                if project is not None and project.archived:
                    raise Forbidden("The project is archived.", slug=ProblemType.ARCHIVED_PROJECT)
        wait_time = spec.wait_time or DEFAULT_WAIT
        if spec.wait and not MIN_WAIT <= wait_time <= MAX_WAIT:
            raise ValidationFailed("wait_time is 1 minute to 8 hours.", errors=[("/wait_time", "out of range")])
        claim.scope = scope_of(claim)
        return claim, project

    async def request(self, principal: Principal, spec: ClaimSpec) -> ClaimResult:
        """P1 inside the open unit of work: lock, clear and promote, decide, write, journal."""
        claim, project = await self.build(principal, spec)
        policy = project.policy if project is not None else await self._policy(principal.org_id, claim.project_id)
        scope = await self._open_one(principal.org_id, claim.scope)
        work = _Work(principal.org_id)
        result = await self._request_in_scope(scope, claim, spec, policy, work)
        await self._flush(work, principal.attribution())
        return result

    async def _request_in_scope(
        self, scope: ClaimScope, claim: Claim, spec: ClaimSpec, policy: CoordinationPolicy, work: _Work
    ) -> ClaimResult:
        now = scope.decided_at
        candidates = await scope.candidates(claim)
        await self._clear_and_promote(scope, candidates, work)
        decision = decide_request(claim, candidates, now=now, policy=policy, wait=spec.wait)
        return await self._apply(scope, claim, spec, policy, decision, work)

    async def _apply(
        self,
        scope: ClaimScope,
        claim: Claim,
        spec: ClaimSpec,
        policy: CoordinationPolicy,
        decision: RequestDecision,
        work: _Work,
    ) -> ClaimResult:
        now = scope.decided_at
        session_id = claim.holder.session_id
        listed = tuple(other.id for other in decision.listed)
        if decision.outcome in (Outcome.RENEWED, Outcome.COVERED):
            assert decision.existing is not None  # noqa: S101 - set for these outcomes by decide_request
            if decision.existing.lease_class is LeaseClass.SESSION and session_id is not None:
                await self._extend(work.org_id, session_id, policy.lease_time, now, [decision.existing])
            return ClaimResult(decision.outcome, decision.existing, listed=decision.listed, decided_at=now)
        if decision.outcome is Outcome.UPGRADE:
            existing = decision.existing
            assert existing is not None  # noqa: S101 - set for an upgrade by decide_request
            work.add(existing.project_id, existing.upgrade(token=await scope.next_fencing_token()))
            await scope.update(existing)
            if session_id is not None:
                await self._extend(work.org_id, session_id, policy.lease_time, now, [existing])
            return ClaimResult(Outcome.UPGRADE, existing, decided_at=now)
        if decision.outcome in (Outcome.GRANT, Outcome.WARN):
            if decision.outcome is Outcome.WARN:
                claim.mode = Mode.INTENT
            token = await scope.next_fencing_token()
            via = "advise_intent" if decision.outcome is Outcome.WARN else "request"
            event = claim.grant(
                token=token, now=now, max_hold=policy.max_hold, lock_time=policy.lock_time, via=via, listed=listed
            )
            work.add(claim.project_id, _with_paths(event, claim, "claimed"))
            await scope.insert(claim)
            if claim.lease_class is LeaseClass.SESSION and session_id is not None:
                await self._extend(work.org_id, session_id, policy.lease_time, now, [claim])
            if decision.outcome is Outcome.WARN and claim.patterns:
                work.add(
                    claim.project_id,
                    DomainEvent(
                        "edit.inside_foreign_claim",
                        "session",
                        session_id or claim.id,
                        {
                            "path": claim.patterns[0].text,
                            "claims": [other.id for other in decision.conflicts],
                            "level": "advise",
                            "decision": "warned",
                        },
                    ),
                )
            return ClaimResult(decision.outcome, claim, decision.conflicts, decision.listed, decided_at=now)
        if decision.outcome is Outcome.QUEUE:
            wait_until = now + (spec.wait_time or DEFAULT_WAIT)
            work.add(
                claim.project_id,
                claim.queue(
                    now=now,
                    wait_until=wait_until,
                    position=decision.position or 1,
                    blocked_by=[other.id for other in decision.blocked_by],
                ),
            )
            await scope.insert(claim)
            return ClaimResult(Outcome.QUEUE, claim, decision.conflicts, decision.listed, decision.position, now)
        reason = decision.deny_reason or "conflict"
        work.add(
            claim.project_id, claim.deny(now=now, reason=reason, conflicts=[other.id for other in decision.conflicts])
        )
        await scope.insert(claim)
        return ClaimResult(Outcome.DENY, claim, decision.conflicts, decision.listed, decided_at=now)

    # -- P2
    async def check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID,
        branch: str | None,
        paths: Sequence[str],
        mode: Mode | None = None,
        held_tokens: Sequence[HeldToken] = (),
        auto_claim: bool = False,
        reason: str | None = None,
    ) -> CheckResult:
        """Read-only unless ``auto_claim``: one candidate query, then the per-path test (no scope lock)."""
        if len(paths) > MAX_PATHS_PER_CHECK:
            raise ValidationFailed("At most 10,000 paths per check.", slug=ProblemType.TOO_MANY_PATHS)
        if auto_claim and not principal.has_scope(Scope.CLAIMS):
            raise Forbidden("auto_claim needs the claims scope.")
        if not paths:
            return CheckResult(())
        for index, path in enumerate(paths):
            try:
                validate_wire_path(path)
            except InvalidPathError as error:
                raise ValidationFailed(
                    error.detail, errors=[(f"/paths/{index}", error.reason)], slug=ProblemType.INVALID_PATH
                ) from error
        project = await self._projects.project_of_path(principal.org_id, source_id, paths[0])
        if project is None:
            return CheckResult(tuple(PathCheck(path, PathAnswer.OK) for path in paths))
        if (
            not principal.can_see_project(project.project_id)
            or await self._projects.role_of(principal, project.project_id) is None
        ):
            raise NotFound("project")
        policy = project.policy
        keys = {path: path_key(path, case_sensitive=policy.case_sensitive) for path in paths}
        prefixes = sorted({ancestor for key in keys.values() for ancestor in ancestor_keys(key)})
        candidates = await self._reader.check_candidates(principal.org_id, source_id, prefixes)
        now = await self._clock.now()
        caller = Holder(principal.session_id, principal.member_id, principal.service_account_id, principal.lane_id)
        branch_key = parse_pattern(branch, case_sensitive=policy.case_sensitive, branch=True).key if branch else None
        exempt = policy.exempt()
        answers = tuple(
            check_path(
                path,
                keys[path],
                branch_key,
                candidates,
                caller=caller,
                mode=mode or policy.auto_mode,
                exempt=exempt,
                now=now,
            )
            for path in paths
        )
        lost = await self._lost(principal, held_tokens, now)
        claimed: list[ClaimResult] = []
        if auto_claim:
            for answer in answers:
                if answer.answer is PathAnswer.OK:
                    from baton_server.coordination.domain.scope import auto_mode_for

                    spec = ClaimSpec(
                        kind=ResourceKind.PATH,
                        mode=auto_mode_for(keys[answer.path], policy),
                        source_id=source_id,
                        patterns=(answer.path,),
                        branch_scope="**",
                        auto=True,
                        created_via="hook",
                        reason=reason,
                    )
                    claimed.append(await self.request(principal, spec))
        return CheckResult(answers, lost, tuple(claimed), now)

    async def _lost(self, principal: Principal, held: Sequence[HeldToken], now: dt.datetime) -> tuple[LostToken, ...]:
        """Tokens the caller sent that are no longer current, with the reason and the new holder (R4.9, R13.5).

        A presented token counts only for the caller's own claims (C-BE-13); fencing numbers are not secrets."""
        lost: list[LostToken] = []
        caller = Holder(principal.session_id, principal.member_id, principal.service_account_id, principal.lane_id)
        for item in held:
            claim = await self._reader.get(principal.org_id, item.claim_id)
            if claim is None or not claim.same_holder(caller):
                lost.append(LostToken(item.claim_id, "unknown", None))
                continue
            if claim.live(now) and claim.fencing_token == item.fencing_token:
                continue
            successor = (
                await self._reader.get(principal.org_id, claim.successor_claim_id) if claim.successor_claim_id else None
            )
            reason = (
                claim.state.value
                if claim.state is not ClaimState.GRANTED
                else ("superseded" if claim.fencing_token != item.fencing_token else "expired")
            )
            lost.append(LostToken(claim.id, reason, successor))
        return tuple(lost)

    # -- P3, P4, P5, P9
    def _owns(self, principal: Principal, claim: Claim) -> bool:
        caller = Holder(principal.session_id, principal.member_id, principal.service_account_id, principal.lane_id)
        if claim.same_holder(caller):
            return True
        return (
            claim.lease_class is LeaseClass.SESSION
            and principal.member_id is not None
            and principal.member_id == claim.holder.member_id
            and principal.session_id is None
        )

    async def release(
        self, principal: Principal, claim_id: uuid.UUID, token: int | None, *, system: bool = False
    ) -> Claim:
        """P3: the holder (or its member, or the system) with the current token; then promote waiters."""
        scope, claim, candidates = await self._locked_claim(principal, claim_id)
        if not system and not self._owns(principal, claim):
            raise NotFound("claim")
        if not system and (token is None or claim.fencing_token != token or not claim.live(scope.decided_at)):
            raise self._token_rejected(principal, claim, token or 0, "release")
        work = _Work(principal.org_id)
        work.add(claim.project_id, claim.release(now=scope.decided_at))
        await scope.update(claim)
        await self._clear_and_promote(scope, candidates, work)
        await self._flush(work, principal.attribution())
        return claim

    async def renew(self, principal: Principal, claim_id: uuid.UUID, token: int) -> tuple[Claim, dt.datetime]:
        """P4 explicit renew: same as a heartbeat for the claim's session, plus ``claim.renewed``; never revives."""
        scope, claim, _ = await self._locked_claim(principal, claim_id)
        if not self._owns(principal, claim):
            raise NotFound("claim")
        now = scope.decided_at
        if claim.fencing_token != token or not claim.live(now):
            raise self._token_rejected(principal, claim, token, "renew")
        policy = await self._policy(principal.org_id, claim.project_id)
        work = _Work(principal.org_id)
        if claim.lease_class is LeaseClass.MEMBER:
            work.add(claim.project_id, claim.renew_lock(now=now, lock_time=policy.lock_time))
            await scope.update(claim)
            lease_end = claim.lease_end or now
        else:
            assert claim.holder.session_id is not None  # noqa: S101 - session-bound claims have a session
            lease_end = await self._leases.extend(principal.org_id, claim.holder.session_id, policy.lease_time, now)
            claim.session_lease_end = lease_end
            work.add(
                claim.project_id,
                claim.event("claim.renewed", {"lease_end": min(lease_end, claim.hold_until or lease_end)}),
            )
        await self._flush(work, principal.attribution())
        return claim, claim.effective_end() or lease_end

    async def withdraw(self, principal: Principal, claim_id: uuid.UUID) -> Claim:
        """P5: the waiting session or its member; later waiters it blocked may now be granted."""
        scope, claim, candidates = await self._locked_claim(principal, claim_id)
        if not self._owns(principal, claim) and claim.holder.member_id != principal.member_id:
            raise NotFound("claim")
        work = _Work(principal.org_id)
        work.add(claim.project_id, claim.withdraw(now=scope.decided_at))
        await scope.update(claim)
        await self._clear_and_promote(scope, candidates, work)
        await self._flush(work, principal.attribution())
        return claim

    async def break_claim(
        self, principal: Principal, claim_id: uuid.UUID, *, reason: str, confirm_active: bool
    ) -> Claim:
        """P9: a maintainer of the claim's project or an admin, with a reason; a refusal is journaled separately."""
        found = await self._reader.get(principal.org_id, claim_id)
        if found is None or not await self._visible(principal, found):
            raise NotFound("claim")
        text = reason.strip()
        if not BREAK_REASON[0] <= len(text) <= BREAK_REASON[1]:
            raise ValidationFailed(
                "A break reason is 10 to 500 characters.",
                errors=[("/reason", "length")],
                slug=ProblemType.REASON_REQUIRED,
            )
        role = await self._projects.role_of(principal, found.project_id) if found.project_id else None
        if role is not ProjectRole.MAINTAINER and principal.org_role is not OrgRole.ADMIN:
            refusal = DomainEvent(
                "access.refused",
                "claim",
                found.id,
                {"operation": "breakClaim", "reason": "forbidden", "target_type": "claim"},
            )

            async def record() -> None:
                await self._journal.record(
                    principal.org_id, ChainRef.organization(principal.org_id), [refusal], principal.attribution()
                )

            raise Forbidden("Only a maintainer of the project or an admin breaks a claim.").recording(record)
        scope, claim, candidates = await self._locked_claim(principal, claim_id)
        now = scope.decided_at
        if not claim.live(now):
            raise Conflict(
                ProblemType.CLAIM_NO_LONGER_HELD,
                "The claim is no longer held.",
                extensions={"claim_state": claim.state.value},
            )
        active = claim.holder.session_id is not None and await self._leases.active(
            principal.org_id, claim.holder.session_id
        )
        if active and not confirm_active:
            raise Conflict(
                ProblemType.CONFIRMATION_REQUIRED, "The holder is active; confirm the break with confirm_active."
            )
        assert principal.member_id is not None or principal.service_account_id is not None  # noqa: S101 - authenticated
        work = _Work(principal.org_id)
        by = principal.member_id or principal.service_account_id or principal.org_id
        work.add(
            claim.project_id,
            claim.break_(
                now=now, by=by, holder_was_active=active, reason=TextField("reason", text, principal.member_id)
            ),
        )
        await scope.update(claim)
        work.notices.append(
            HolderNotice(
                principal.org_id, claim.holder.session_id, claim.holder.member_id, claim.id, "broken", claim.project_id
            )
        )
        await self._clear_and_promote(scope, candidates, work)
        await self._flush(work, principal.attribution())
        return claim

    # -- P7 sweeper
    async def sweep_scope(self, org_id: uuid.UUID, scope_name: str, attribution: Attribution) -> int:
        """One scope in its own transaction: lock, re-check ``live``, expire, promote (P7, P8)."""
        scope = await self._open_one(org_id, scope_name)
        candidates = await scope.candidates()
        work = _Work(org_id)
        await self._clear_and_promote(scope, candidates, work)
        await self._flush(work, attribution)
        return sum(len(events) for events in work.events.values())

    # -- P10 handoffs
    async def carry(
        self, principal: Principal, claim_ids: Sequence[uuid.UUID], handoff_id: uuid.UUID, expires_at: dt.datetime
    ) -> list[Claim]:
        """The sender's live claims, not carried by another pending handoff, follow the handoff's expiry (R35.11)."""
        found = [await self._reader.get(principal.org_id, claim_id) for claim_id in claim_ids]
        claims = [claim for claim in found if claim is not None]
        if len(claims) != len(claim_ids):
            raise NotFound("claim")
        scopes = await self._scopes.open(principal.org_id, sorted({claim.scope for claim in claims}))
        carried: list[Claim] = []
        for claim_id in claim_ids:
            claim = await self._current(scopes, principal.org_id, claim_id)
            scope = scopes[claim.scope]
            if not self._owns(principal, claim) or not claim.live(scope.decided_at):
                raise Conflict(ProblemType.CLAIM_NO_LONGER_HELD, "Only live claims of the sender are handed off.")
            if claim.carried_by_handoff_id is not None and claim.carried_by_handoff_id != handoff_id:
                raise Conflict(ProblemType.CARRIED_ELSEWHERE, "The claim is carried by another pending handoff.")
            claim.carry(handoff_id, expires_at)
            await scope.update(claim)
            carried.append(claim)
        return carried

    async def _current(self, scopes: Mapping[str, ClaimScope], org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim:
        found = await self._reader.get(org_id, claim_id)
        if found is None:
            raise NotFound("claim")
        for claim in await scopes[found.scope].candidates():
            if claim.id == claim_id:
                return claim
        return found

    async def accept(
        self,
        principal: Principal,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        *,
        receiver: Holder,
        attribution: Attribution,
    ) -> list[Claim]:
        """R35.6: each carried claim ends ``transferred``; the receiver gets a new claim with a new token."""
        return await self._move(
            principal.org_id, claim_ids, handoff_id, receiver, attribution, accept=True, release_reason="transferred"
        )

    async def return_to_sender(
        self,
        org_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        *,
        sender_live: bool,
        expired: bool,
        attribution: Attribution,
    ) -> list[Claim]:
        """R35.7: back to the sender's live session with a new token, else released (or expired at the window end)."""
        return await self._move(
            org_id,
            claim_ids,
            handoff_id,
            None,
            attribution,
            accept=False,
            release_reason="handoff_window" if expired else "returned",
            sender_live=sender_live,
        )

    async def _move(
        self,
        org_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        receiver: Holder | None,
        attribution: Attribution,
        *,
        accept: bool,
        release_reason: str,
        sender_live: bool = False,
    ) -> list[Claim]:
        found = [await self._reader.get(org_id, claim_id) for claim_id in claim_ids]
        claims = [claim for claim in found if claim is not None]
        scopes = await self._scopes.open(org_id, sorted({claim.scope for claim in claims}))
        work = _Work(org_id)
        new_claims: list[Claim] = []
        for claim_id in claim_ids:
            claim = await self._current(scopes, org_id, claim_id)
            scope = scopes[claim.scope]
            now = scope.decided_at
            if claim.state is not ClaimState.GRANTED or claim.carried_by_handoff_id != handoff_id:
                continue
            policy = await self._policy(org_id, claim.project_id)
            holder = receiver if accept else claim.holder
            if accept or sender_live:
                assert holder is not None  # noqa: S101 - a receiver is given when accepting
                lease_class = LeaseClass.MEMBER if claim.kind is ResourceKind.ITEM else LeaseClass.SESSION
                successor = claim.successor_for(claim_id=uuid7(), holder=holder, lease_class=lease_class, now=now)
                work.add(
                    claim.project_id,
                    claim.transfer(
                        now=now,
                        to_claim=successor.id,
                        handoff=handoff_id,
                        reason="transferred" if accept else "returned",
                    ),
                )
                await scope.update(claim)
                token = await scope.next_fencing_token()
                work.add(
                    claim.project_id,
                    successor.grant(
                        token=token,
                        now=now,
                        max_hold=policy.max_hold,
                        lock_time=policy.lock_time,
                        via="handoff" if accept else "return",
                    ),
                )
                await scope.insert(successor)
                if successor.lease_class is LeaseClass.SESSION and holder.session_id is not None:
                    await self._extend(org_id, holder.session_id, policy.lease_time, now, [successor])
                new_claims.append(successor)
            else:
                state = ClaimState.EXPIRED if release_reason == "handoff_window" else ClaimState.RELEASED
                claim.end(now=now, state=state, reason=release_reason)
                event_type = "claim.expired" if state is ClaimState.EXPIRED else "claim.released"
                work.add(claim.project_id, claim.event(event_type, {"reason": release_reason}))
                await scope.update(claim)
            await self._clear_and_promote(scope, await scope.candidates(), work)
        await self._flush(work, attribution)
        return new_claims

    # -- P11
    async def extend_by_move(
        self, principal: Principal, *, source_id: uuid.UUID, moves: Sequence[tuple[str, str]]
    ) -> list[uuid.UUID]:
        """EC-7: a move inside the holder's own live claim adds the new path to that claim (same token)."""
        extended: list[uuid.UUID] = []
        project = await self._projects.project_of_path(principal.org_id, source_id, moves[0][0]) if moves else None
        if project is None:
            return extended
        policy = project.policy
        scope = await self._open_one(principal.org_id, f"path:{source_id}")
        candidates = await scope.candidates()
        caller = Holder(principal.session_id, principal.member_id, principal.service_account_id, principal.lane_id)
        work = _Work(principal.org_id)
        now = scope.decided_at
        for moved_from, moved_to in moves:
            from_key = path_key(moved_from, case_sensitive=policy.case_sensitive)
            owner = next(
                (
                    claim
                    for claim in candidates
                    if claim.live(now)
                    and claim.same_holder(caller)
                    and claim.mode is not Mode.INTENT
                    and any(p.pattern.covers_path(from_key) for p in claim.patterns)
                ),
                None,
            )
            if owner is None:
                continue
            pattern = ClaimPattern(parse_pattern(moved_to, case_sensitive=policy.case_sensitive))
            probe = Claim(
                org_id=owner.org_id,
                id=owner.id,
                kind=owner.kind,
                scope=owner.scope,
                lease_class=owner.lease_class,
                holder=owner.holder,
                mode=owner.mode,
                state=ClaimState.WAITING,
                requested_at=now,
                source_id=owner.source_id,
                branch_scope=owner.branch_scope,
                patterns=(pattern,),
            )
            if any(probe.conflicts_with(other) for other in candidates if other.live(now)):
                continue
            work.add(owner.project_id, owner.extend(pattern=pattern, moved_from=moved_from))
            await scope.update(owner)
            extended.append(owner.id)
        await self._flush(work, principal.attribution())
        return extended

    # -- P13
    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
    ) -> tuple[int, int]:
        """Release the session's granted claims and waiting requests (``session_end``) and promote waiters, scopes
        locked before the session row is touched; returns (claims released, waiting removed)."""
        scopes_of_session = sorted(await self._reader.scopes_of_session(org_id, session_id))
        released = waiting = 0
        batches = [
            scopes_of_session[i : i + SESSION_END_BATCH] for i in range(0, len(scopes_of_session), SESSION_END_BATCH)
        ] or [[]]
        for index, batch in enumerate(batches):
            opened = await self._scopes.open(org_id, batch) if batch else {}
            decided = next(iter(opened.values())).decided_at if opened else await self._clock.decision_time()
            if index == 0:
                await self._leases.end(org_id, session_id, decided)
                if first_batch is not None:
                    await first_batch(decided)
            work = _Work(org_id)
            for name in batch:
                scope = opened[name]
                candidates = await scope.candidates()
                for claim in candidates:
                    if claim.holder.session_id != session_id or claim.lease_class is not LeaseClass.SESSION:
                        continue
                    if claim.state is ClaimState.GRANTED and claim.carried_by_handoff_id is None:
                        work.add(claim.project_id, claim.release(now=scope.decided_at, reason="session_end"))
                        await scope.update(claim)
                        released += 1
                    elif claim.state is ClaimState.WAITING:
                        claim.end(
                            now=scope.decided_at,
                            state=ClaimState.RELEASED,
                            reason=reason
                            if reason in ("token_revoked", "device_lost", "member_removed")
                            else "session_end",
                        )
                        work.add(claim.project_id, claim.event("claim.withdrawn", {}))
                        await scope.update(claim)
                        waiting += 1
                await self._clear_and_promote(scope, candidates, work)
            await self._flush(work, attribution)
        return released, waiting

    # -- P12 and P4 lock renewal
    async def lock_item(
        self,
        principal: Principal,
        *,
        item_id: uuid.UUID,
        project_id: uuid.UUID,
        branch: str | None,
    ) -> ClaimResult:
        """The work item lock: an exclusive member-bound claim on ``item:<id>`` (R24.1)."""
        spec = ClaimSpec(
            kind=ResourceKind.ITEM, item_id=item_id, project_id=project_id, linked_branch=branch, created_via="api"
        )
        result = await self.request(principal, spec)
        if result.outcome is Outcome.DENY:
            holder = result.conflicts[0].holder if result.conflicts else None
            raise Conflict(
                ProblemType.ITEM_LOCKED,
                "Another member holds the lock of this item.",
                extensions={"holder": {"member": holder.member_id} if holder else None},
            )
        return result

    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool:
        """Release on release, done, cancel and delegate (R24.5), whoever holds it: the work context decided who
        may close or delegate the item (its holder, a maintainer, a reported merge). No-op when nothing holds it."""
        locks = await self._reader.item_locks(principal.org_id, [item_id])
        mine = [claim for claim in locks if claim.state is ClaimState.GRANTED and await self._visible(principal, claim)]
        if not mine:
            return False
        scope = await self._open_one(principal.org_id, mine[0].scope)
        candidates = await scope.candidates()
        work = _Work(principal.org_id)
        for claim in candidates:
            if claim.id == mine[0].id and claim.state is ClaimState.GRANTED:
                work.add(claim.project_id, claim.release(now=scope.decided_at, reason=reason))
                await scope.update(claim)
        await self._clear_and_promote(scope, candidates, work)
        await self._flush(work, principal.attribution())
        return True

    async def item_locks(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Claim]:
        now = await self._clock.now()
        return {
            claim.item_id: claim
            for claim in await self._reader.item_locks(org_id, item_ids)
            if claim.item_id and claim.live(now)
        }

    async def renew_locks_on_branch(self, principal: Principal, *, project_id: uuid.UUID, branch: str) -> int:
        """After a heartbeat commits: renew the member's locks linked to the session's branch, one per transaction
        each inside its ``item:`` scope lock, never reviving a due lock (P4)."""
        if principal.member_id is None:
            return 0
        policy = await self._policy(principal.org_id, project_id)
        now = await self._clock.now()
        due_soon = await self._reader.locks_on_branch(
            principal.org_id, principal.member_id, project_id, branch, now + policy.lock_time - dt.timedelta(minutes=5)
        )
        renewed = 0
        for lock in due_soon:
            scope = await self._open_one(principal.org_id, lock.scope)
            current = next((claim for claim in await scope.candidates() if claim.id == lock.id), None)
            if current is None or not current.live(scope.decided_at):
                continue
            work = _Work(principal.org_id)
            work.add(current.project_id, current.renew_lock(now=scope.decided_at, lock_time=policy.lock_time))
            await scope.update(current)
            await self._flush(work, principal.attribution())
            renewed += 1
        return renewed


def _with_paths(event: DomainEvent, claim: Claim, role: str) -> DomainEvent:
    if claim.source_id is None:
        return event
    mentions = tuple(
        PathMention(claim.source_id, pattern.text, pattern.pattern.pattern_key, role) for pattern in claim.patterns
    )
    return DomainEvent(
        event.type, event.subject_type, event.subject_id, event.payload, event.texts, event.type_version, mentions
    )
