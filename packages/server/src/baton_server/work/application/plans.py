"""Plan and spec use cases (R26): create, read a version, list, revise, approve, supersede, anchors, body drift.

Plans live in a project or an initiative and follow their rights: contributors write and revise, maintainers
supersede, and approval follows the policy (``approvals.plan_approvers``; agents only when
``approvals.agent_approvals_for`` lists ``plan``), never by the member who wrote the current body (R26.3).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pyfly.container import component, service

from baton_protocol.ids import InvalidTypeIdError, decode, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.work.application.ports import (
    Directory,
    Inbox,
    PlanQuery,
    PlanRepository,
    SearchIndex,
    WorkHistory,
)
from baton_server.work.application.services import HIDING_KINDS, not_kept, require_scope, seen_plans
from baton_server.work.application.views import Person, PlanView, RevisionView
from baton_server.work.domain.ids import is_plan_id, new_human_id
from baton_server.work.domain.imports import ImportedChange, original
from baton_server.work.domain.plans import BODY_LIMIT, Anchor, Plan, PlanKind, PlanState, template_body
from baton_server.work.domain.search import plan_document
from baton_server.work.domain.values import parse_enum

REASON_LIMIT = 2_000


@dataclass(frozen=True, slots=True)
class ImportedPlan:
    """One devkit version of a plan, imported: the plan, and the human id of the plan its ``supersedes`` names when
    that plan stays as it was because the importer does not maintain its project or initiative (None when it was
    superseded, needed nothing, or is unknown or hidden to the importer, which the import never tells apart)."""

    plan_id: uuid.UUID
    not_superseded: str | None = None


class PlanApprovals(Protocol):
    """The ledger's approval records (``approval.recorded``, R33): ``plan.approved`` names the approval it made."""

    async def record_plan_approval(
        self, principal: Principal, *, plan_id: uuid.UUID, human_id: str, version: int, project_id: uuid.UUID | None
    ) -> uuid.UUID: ...


@dataclass(frozen=True, slots=True)
class BodyCheck:
    matches: bool
    recorded_sha256: str
    version: int


@component
@dataclass(slots=True)
class PlanDeps:
    plans: PlanRepository
    search: SearchIndex
    portfolio: PortfolioApi
    directory: Directory
    journal: Journal
    clock: DatabaseClock
    inbox: Inbox | None = None
    approvals: PlanApprovals | None = None
    history: WorkHistory | None = None


@service
class PlanService:
    def __init__(self, deps: PlanDeps) -> None:
        self._d = deps

    def _history(self) -> WorkHistory:
        """The history read behind ``as_of``; 422 while it is not bound."""
        if self._d.history is None:
            raise not_kept("plans")
        return self._d.history

    async def _then(self, org_id: uuid.UUID, plan: Plan, moment: AsOf) -> Plan:
        """The plan as it stood at ``moment``, its revision and anchors of then; 404 ``did_not_exist_as_of`` when it
        was created after it (checked once today's rights let the reader see it)."""
        past = await self._history().plan(org_id, plan.id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("plan", moment.committed_at)
        return past

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field_name: str, text: str, limit: int) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=principal.member_id, limit=limit
        )

    async def _imported_text(
        self, principal: Principal, field_name: str, text: str, limit: int, author: uuid.UUID | None
    ) -> TextField:
        """A text of an imported plan: as its original member wrote it, or by nobody when devkit names none or
        baton composed it; never by the importing member, whose journal entry records the import (D372)."""
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=author, limit=limit
        )

    async def resolve_plan(self, org_id: uuid.UUID, ref: str) -> Plan:
        plan: Plan | None = None
        if is_plan_id(ref):
            plan = await self._d.plans.get_by_human_id(org_id, ref)
        elif is_typeid(ref, "pln"):
            try:
                plan = await self._d.plans.get(org_id, decode(ref, "pln"))
            except InvalidTypeIdError:
                plan = None
        if plan is None:
            raise NotFound("plan")
        return plan

    async def _role(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        needed: ProjectRole,
        scope: Scope,
        writable: bool = False,
    ) -> ProjectRole:
        """The caller's role on the plan's scope; for an initiative, its best role among the member projects."""
        if project_id is not None:
            info = await self._d.portfolio.require_project(
                principal, project_id, needed, scope=scope, writable=writable
            )
            return info.role or ProjectRole.VIEWER
        if initiative_id is None:
            raise NotFound("plan")
        access = await self._d.portfolio.require_initiative(
            principal, initiative_id, write=needed is not ProjectRole.VIEWER, scope=scope
        )
        roles = await self._d.portfolio.roles(principal)
        held = [roles[pid] for pid in access.project_ids if pid in roles]
        best = max(held, key=lambda role: {"viewer": 0, "contributor": 1, "maintainer": 2}[role.value])
        if not best.at_least(needed):
            raise Forbidden(f"This needs the {needed.value} role on a member project.")
        return best

    async def _plan_role(
        self, principal: Principal, plan: Plan, *, needed: ProjectRole, scope: Scope, writable: bool = False
    ) -> ProjectRole:
        """The caller's role on an existing plan's project or initiative. One the caller may not see answers as an
        unknown plan does, so no operation that names the plan tells that it exists (R1.5)."""
        try:
            return await self._role(
                principal,
                project_id=plan.project_id,
                initiative_id=plan.initiative_id,
                needed=needed,
                scope=scope,
                writable=writable,
            )
        except NotFound as hidden:
            if hidden.slug is not ProblemType.NOT_FOUND or hidden.kind not in HIDING_KINDS:
                raise
            raise NotFound("plan") from None

    async def role_on(self, principal: Principal, plan: Plan, *, needed: ProjectRole, scope: Scope) -> ProjectRole:
        """The caller's role on the plan's project or initiative (404 as an unknown plan when it may not see them,
        403 below ``needed``)."""
        return await self._plan_role(
            principal, plan, needed=needed, scope=scope, writable=needed is not ProjectRole.VIEWER
        )

    async def require_visible(self, principal: Principal, plan: Plan) -> None:
        """404 as an unknown plan when the caller may not see the plan's project or initiative (R1.5). It reads no
        role and no scope, so an operation that answers its own rights first (a person's own hand, the plan's owner)
        decides before them that the plan exists for this caller."""
        if plan.id not in await seen_plans(self._d.portfolio, principal, [plan]):
            raise NotFound("plan")

    async def plan_by_id(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan | None:
        return await self._d.plans.get(org_id, plan_id)

    async def plans_by_id(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Plan]:
        """The plans of ``plan_ids`` that exist, by id, in one read."""
        return await self._d.plans.many(org_id, plan_ids)

    async def view(self, principal: Principal, plan: Plan) -> PlanView:
        return await self._view(principal, plan)

    async def record(self, principal: Principal, plan: Plan, events: Sequence[DomainEvent]) -> None:
        await self._record(principal, plan, events)

    async def text(self, principal: Principal, field_name: str, text: str) -> TextField:
        return await self._text(principal, field_name, text, REASON_LIMIT)

    def _chain(self, plan: Plan) -> ChainRef:
        if plan.project_id is not None:
            return ChainRef.project(plan.project_id)
        if plan.initiative_id is None:
            raise ValueError("a plan belongs to a project or an initiative")
        return ChainRef.initiative(plan.initiative_id)

    async def _record(self, principal: Principal, plan: Plan, events: Sequence[DomainEvent]) -> None:
        if events:
            await self._d.journal.record(
                principal.org_id, self._chain(plan), events, principal.attribution(), project_id=plan.project_id
            )

    async def _mention(self, principal: Principal, plan: Plan, body: str) -> None:
        if self._d.inbox is not None and "@" in body:
            await self._d.inbox.mention(
                principal,
                source_type="plan_revision",
                source_id=plan.id,
                text=body,
                project_id=plan.project_id,
                ref=f"plan:{plan.human_id}",
            )

    async def _people(self, org_id: uuid.UUID, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, Person]:
        wanted = {member for member in ids if member is not None}
        found = await self._d.directory.members(org_id, wanted)
        return {m.id: Person(m.id, m.display_name, m.former) for m in found.values()}

    async def _view(self, principal: Principal, plan: Plan, *, body_version: int | None = None) -> PlanView:
        org_id = principal.org_id
        projects = await self._d.portfolio.projects(org_id, [plan.project_id] if plan.project_id else [])
        slugs = await self._d.portfolio.initiative_slugs(org_id, [plan.initiative_id] if plan.initiative_id else [])
        superseded: str | None = None
        if plan.superseded_by_plan_id is not None:
            other = await self._d.plans.get(org_id, plan.superseded_by_plan_id)
            superseded = other.human_id if other else None
        people = await self._people(
            org_id,
            {
                plan.approved_by_member_id,
                plan.body.author_member_id,
                plan.owner_member_id,
                plan.default_accountable_member_id,
            },
        )
        milestones = await self._d.portfolio.milestone_refs(org_id, [plan.milestone_id] if plan.milestone_id else [])
        owner = people.get(plan.owner_member_id) if plan.owner_member_id is not None else None
        return PlanView(
            plan,
            projects[plan.project_id].key if plan.project_id is not None and plan.project_id in projects else None,
            slugs.get(plan.initiative_id) if plan.initiative_id else None,
            people,
            superseded,
            body_version,
            owner_active=owner is not None and not owner.former,
            milestone=milestones.get(plan.milestone_id) if plan.milestone_id is not None else None,
        )

    # -- use cases -----------------------------------------------------------------------------------------------

    async def create_plan(
        self,
        principal: Principal,
        *,
        kind: str,
        title: str,
        body: str | None,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        path_hint: str | None = None,
        reason: str | None = None,
        imported: bool = False,
    ) -> PlanView:
        await self._role(
            principal,
            project_id=project_id,
            initiative_id=initiative_id,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.PLANS,
            writable=True,
        )
        chosen = parse_enum(PlanKind, kind, "/kind")
        now = await self._d.clock.now()
        text = template_body(chosen) if body is None else body  # left out: the kind's sections (R26.1)
        stored_body = await self._text(principal, "body", text, BODY_LIMIT)
        why = await self._text(principal, "reason", reason, REASON_LIMIT) if reason else None
        project = (
            (await self._d.portfolio.projects(principal.org_id, [project_id])).get(project_id) if project_id else None
        )
        plan, revision, events = Plan.create(
            id=uuid7(),
            org_id=principal.org_id,
            human_id=new_human_id("plan", now),
            kind=chosen,
            project_id=project_id,
            initiative_id=initiative_id,
            title=title,
            body=stored_body,
            reason=why,
            member_id=principal.member_id,
            now=now,
            path_hint=path_hint,
            imported=imported,
            open_to_take=project.open_to_take_default if project is not None else False,
        )
        revision = dataclasses.replace(revision, attribution=principal.attribution())
        await self._d.plans.add(plan, revision)
        await self._d.search.upsert(principal.org_id, plan_document(plan))
        await self._record(principal, plan, events)
        await self._mention(principal, plan, text)
        return await self._view(principal, plan)

    async def import_plan(
        self,
        principal: Principal,
        *,
        human_id: str | None,
        path: str,
        title: str,
        kind: str,
        status: str,
        version: int,
        body: str,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        supersedes: str | None = None,
        created_at: dt.datetime | None = None,
        original_member: uuid.UUID | None = None,
        approved_by: uuid.UUID | None = None,
        history: Sequence[ImportedChange] = (),
    ) -> ImportedPlan:
        """One devkit version of a plan, spec or doc (R32.4), in order from v1: the first creates the plan with its
        human id (an unversioned file is found again by its path), a later one revises it when its body or title
        changed, an approved status records the approval devkit gave, by ``approved_by``, and ``supersedes`` marks
        the older plan when the importer maintains its project or initiative. Runs in the importer's batch unit; the
        principal carries trust ``imported``. Its body is stored as its original member wrote it and a reason as its
        changelog entry's member wrote it; a plan devkit names nobody for is created and revised by nobody, and the
        importing member owns its work (D371). An approval needs its approver: an approved status without
        ``approved_by`` leaves the plan a draft (D393)."""
        if human_id is not None and not is_plan_id(human_id):
            raise ValidationFailed("Not a devkit plan id.", errors=[("/human_id", "not a plan id")])
        chosen_status = parse_enum(PlanState, status, "/status")
        await self._role(
            principal,
            project_id=project_id,
            initiative_id=initiative_id,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.IMPORT,
            writable=True,
        )
        org_id = principal.org_id
        now = await self._d.clock.now()
        found = (
            await self._d.plans.get_by_human_id(org_id, human_id)
            if human_id is not None
            else await self._d.plans.get_imported_by_path(org_id, path)
        )
        entry = next((change for change in history if change.version == version and change.why), None)
        why = (
            await self._imported_text(principal, "reason", entry.why, REASON_LIMIT, entry.original_member)
            if entry is not None and entry.why
            else None
        )
        provenance = original(created_at, original_member)
        if found is None:
            # Version 1 needs no reason (plan_revisions_reason_ck, D233), but an imported plan still gets one: the
            # devkit version it came from, when its devkit history gives none.
            why = why or await self._imported_text(principal, "reason", f"devkit version {version}", REASON_LIMIT, None)
            plan, revision, events = Plan.create(
                id=uuid7(),
                org_id=org_id,
                human_id=human_id or new_human_id("plan", now),
                kind=parse_enum(PlanKind, kind, "/kind"),
                project_id=project_id,
                initiative_id=initiative_id,
                title=title,
                body=await self._imported_text(principal, "body", body, BODY_LIMIT, original_member),
                reason=why,
                member_id=original_member,
                now=now,
                path_hint=path,
                imported=True,
                owner_member_id=original_member or principal.member_id,
            )
            events = [dataclasses.replace(events[0], payload={**events[0].payload, **provenance})]
            await self._d.plans.add(plan, dataclasses.replace(revision, attribution=principal.attribution()))
            stored = plan.version
        else:
            plan = found
            stored = plan.version
            events = []
            if body != plan.body.text or title != plan.title:
                stored_body = (
                    plan.body
                    if body == plan.body.text
                    else await self._imported_text(principal, "body", body, BODY_LIMIT, original_member)
                )
                reason = why or await self._imported_text(
                    principal, "reason", f"devkit version {version}", REASON_LIMIT, None
                )
                revision, events = plan.revise(
                    body=stored_body,
                    reason=reason,
                    title=title,
                    based_on=stored,
                    member_id=original_member,
                    now=now,
                )
                events = [dataclasses.replace(events[0], payload={**events[0].payload, **provenance})]
                await self._d.plans.save(
                    plan, based_on=stored, revision=dataclasses.replace(revision, attribution=principal.attribution())
                )
                stored = plan.version
        if (
            chosen_status is PlanState.APPROVED
            and approved_by is not None
            and plan.state is PlanState.DRAFT
            and self._d.approvals is not None
        ):
            approval_id = await self._d.approvals.record_plan_approval(
                principal, plan_id=plan.id, human_id=plan.human_id, version=plan.version, project_id=plan.project_id
            )
            revision, approved = plan.record_imported_approval(approver=approved_by, approval_id=approval_id, now=now)
            approval = original(created_at, approved_by)
            events += [dataclasses.replace(approved[0], payload={**approved[0].payload, **approval})]
            await self._d.plans.save(
                plan, based_on=stored, revision=dataclasses.replace(revision, attribution=principal.attribution())
            )
        await self._d.search.upsert(org_id, plan_document(plan))
        await self._record(principal, plan, events)
        kept = await self._import_supersede(principal, supersedes, plan, provenance) if supersedes else None
        return ImportedPlan(plan.id, kept)

    async def _import_supersede(
        self, principal: Principal, older_ref: str, by: Plan, provenance: dict[str, object]
    ) -> str | None:
        """The older plan devkit names, superseded by ``by`` when the importer maintains its project or initiative,
        as ``supersedePlan`` needs: one the importer may not see stays like an unknown id, and one they see but do not
        maintain stays and its human id is answered, for the import's report."""
        older = await self._d.plans.get_by_human_id(principal.org_id, older_ref)
        if older is None or older.state is PlanState.SUPERSEDED or older.id == by.id or older.kind is PlanKind.DOC:
            return None
        try:
            await self._role(
                principal,
                project_id=older.project_id,
                initiative_id=older.initiative_id,
                needed=ProjectRole.MAINTAINER,
                scope=Scope.IMPORT,
            )
        except NotFound:
            return None
        except Forbidden:
            return older.human_id
        reason = await self._imported_text(
            principal, "reason", f"Superseded by {by.human_id} in devkit", REASON_LIMIT, None
        )
        events = older.supersede(by_plan_id=by.id, reason=reason)
        await self._d.plans.save(older, based_on=older.version, revision=None)
        await self._record(
            principal, older, [dataclasses.replace(events[0], payload={**events[0].payload, **provenance})]
        )
        return None

    async def plan(
        self, principal: Principal, ref: str, *, version: int | None = None, moment: AsOf | None = None
    ) -> PlanView:
        """``getPlan``; as of ``moment``, the plan as it stood then, and a ``version`` it had by then."""
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._plan_role(
            principal,
            plan,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        if moment is not None:
            plan = await self._then(principal.org_id, plan, moment)
        if version is None or version == plan.version:
            return await self._view(principal, plan)
        if version > plan.version:
            raise NotFound("plan version")
        revision = await self._d.plans.revision(principal.org_id, plan.id, version)
        if revision is None:
            raise NotFound("plan version")
        past = dataclasses.replace(plan, body=revision.body, sha256=revision.sha256)
        return await self._view(principal, past, body_version=version)

    async def list_plans(
        self,
        principal: Principal,
        *,
        limit: int | None,
        cursor: str | None,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        kind: str | None = None,
        state: str | None = None,
        text: str | None = None,
        moment: AsOf | None = None,
    ) -> Page[PlanView]:
        """``listPlans``; as of ``moment``, the plans that matched then, each as it stood then."""
        require_scope(principal, Scope.READ)
        roles = await self._d.portfolio.roles(principal)
        initiatives = await self._d.portfolio.initiatives(principal)
        query = PlanQuery(
            visible_projects=frozenset(roles),
            visible_initiatives=frozenset(initiatives),
            project_id=project_id,
            initiative_id=initiative_id,
            kind=parse_enum(PlanKind, kind, "/kind") if kind else None,
            state=parse_enum(PlanState, state, "/state") if state else None,
            text=text,
        )
        wanted = PageRequest.of(limit, cursor)
        if moment is None:
            page = await self._d.plans.list(principal.org_id, query, wanted)
        else:
            page = await self._history().plans(principal.org_id, query, wanted, moment=moment)
        return Page([await self._view(principal, plan) for plan in page.items], page.next_cursor)

    async def revise_plan(
        self, principal: Principal, ref: str, *, body: str, title: str | None, reason: str, based_on: int | None
    ) -> PlanView:
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._plan_role(
            principal,
            plan,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.PLANS,
            writable=True,
        )
        stored_body = plan.body if body == plan.body.text else await self._text(principal, "body", body, BODY_LIMIT)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored = plan.version
        revision, events = plan.revise(
            body=stored_body,
            reason=why,
            title=title,
            based_on=based_on,
            member_id=principal.member_id,
            now=await self._d.clock.now(),
        )
        revision = dataclasses.replace(revision, attribution=principal.attribution())
        await self._d.plans.save(plan, based_on=stored, revision=revision)
        await self._d.search.upsert(principal.org_id, plan_document(plan))
        await self._record(principal, plan, events)
        if revision.body_changed:
            await self._mention(principal, plan, body)
        return await self._view(principal, plan)

    async def revisions(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None, moment: AsOf | None = None
    ) -> Page[RevisionView]:
        """The plan's revisions, newest first; as of ``moment``, those recorded by then."""
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._plan_role(
            principal,
            plan,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        if moment is not None:
            await self._then(principal.org_id, plan, moment)
        page = await self._d.plans.revisions(principal.org_id, plan.id, PageRequest.of(limit, cursor), moment=moment)
        ids: set[uuid.UUID | None] = {r.member_id for r in page.items} | {
            r.reason.author_member_id for r in page.items if r.reason
        }
        people = await self._people(principal.org_id, ids)
        return Page([RevisionView(revision, people) for revision in page.items], page.next_cursor)

    async def _may_approve(self, principal: Principal, plan: Plan, role: ProjectRole) -> bool:
        """Whether the caller's role lets them approve the project's plans; 403 ``person-required`` for a token an
        agent holds (the device token without a used person confirmation included, ADR 0047) unless the policy
        lets agents approve plans."""
        policy = (await self._d.portfolio.effective_policy(principal.org_id, plan.project_id)).values
        approvals: dict[str, Any] = dict(policy.get("approvals", {}))
        needed = (
            ProjectRole.CONTRIBUTOR if approvals.get("plan_approvers") == "contributors" else ProjectRole.MAINTAINER
        )
        if channel_of(principal) is Channel.AGENT and "plan" not in approvals.get("agent_approvals_for", []):
            raise PersonRequired(
                "The policy does not let agents approve plans; your person approves it.",
                console_path=f"/plans/{plan.human_id}",
            )
        return role.at_least(needed)

    async def approve_plan(self, principal: Principal, ref: str, *, version: int, reason: str | None) -> PlanView:
        plan = await self.resolve_plan(principal.org_id, ref)
        role = await self._plan_role(
            principal,
            plan,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.PLANS,
            writable=True,
        )
        if principal.member_id is None:
            raise Forbidden("A person approves a plan.")
        may_approve = await self._may_approve(principal, plan, role)
        why = await self._text(principal, "reason", reason, REASON_LIMIT) if reason else None
        approval_id: uuid.UUID | None = None
        if self._d.approvals is not None:
            approval_id = await self._d.approvals.record_plan_approval(
                principal, plan_id=plan.id, human_id=plan.human_id, version=version, project_id=plan.project_id
            )
        stored = plan.version
        revision, events = plan.approve(
            version=version,
            approver=principal.member_id,
            approver_may_approve=may_approve,
            reason=why,
            now=await self._d.clock.now(),
            approval_id=approval_id,
        )
        revision = dataclasses.replace(revision, attribution=principal.attribution())
        await self._d.plans.save(plan, based_on=stored, revision=revision)
        await self._record(principal, plan, events)
        return await self._view(principal, plan)

    async def require_supersede(self, principal: Principal, plan: Plan, successor: Plan) -> None:
        """``supersedePlan``'s rights: a maintainer of the superseded plan's project or initiative, and write (a
        contributor or above) on the successor's, which takes its work (D494). The answers come in the order
        ``role_on`` applies them: 404 for either plan the caller may not see, decided before any right, so a
        successor it may not see answers as an unknown one whatever its rights (R1.5); then the superseded plan's,
        403 below maintainer and then 409 ``archived-project`` when its project is archived; then the successor's,
        403 below contributor (a viewer included) and then 409 when its project is archived. So a caller who
        maintains an archived plan's project hears 409 even when it may not write the successor."""
        await self.require_visible(principal, plan)
        await self.require_visible(principal, successor)
        await self.role_on(principal, plan, needed=ProjectRole.MAINTAINER, scope=Scope.PLANS)
        await self.role_on(principal, successor, needed=ProjectRole.CONTRIBUTOR, scope=Scope.PLANS)

    async def supersede_plan(
        self,
        principal: Principal,
        ref: str,
        *,
        by: str,
        reason: str,
        moved_items: tuple[uuid.UUID, ...] = (),
        moved_runs: tuple[uuid.UUID, ...] = (),
    ) -> PlanView:
        plan = await self.resolve_plan(principal.org_id, ref)
        successor = await self.resolve_plan(principal.org_id, by)
        await self.require_supersede(principal, plan, successor)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored = plan.version
        events = plan.supersede(by_plan_id=successor.id, reason=why, moved_items=moved_items, moved_runs=moved_runs)
        await self._d.plans.save(plan, based_on=stored, revision=None)
        await self._record(principal, plan, events)
        return await self._view(principal, plan)

    async def anchors(self, principal: Principal, ref: str, *, moment: AsOf | None = None) -> tuple[Plan, list[Anchor]]:
        """The plan's anchors by first version; as of ``moment``, the anchors it had then."""
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._plan_role(
            principal,
            plan,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        if moment is not None:
            plan = await self._then(principal.org_id, plan, moment)
        return plan, sorted(plan.anchors.values(), key=lambda anchor: (anchor.first_version, anchor.anchor))

    async def verify_body(self, principal: Principal, ref: str, *, sha256: str) -> BodyCheck:
        """devkit's copy of the body against the recorded hash; drift is journaled (R26.6)."""
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._plan_role(
            principal,
            plan,
            needed=ProjectRole.VIEWER,
            scope=Scope.PLANS,
        )
        events = plan.check_body(sha256)
        await self._record(principal, plan, events)
        return BodyCheck(not events, plan.sha256, plan.version)
