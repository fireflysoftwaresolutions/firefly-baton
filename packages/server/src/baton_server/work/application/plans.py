"""Plan and spec use cases (R26): create, read a version, list, revise, approve, supersede, anchors, body drift.

Plans live in a project or an initiative and follow their rights: contributors write and revise, maintainers
supersede, and approval follows the policy (``approvals.plan_approvers``; agents only when
``approvals.agent_approvals_for`` lists ``plan``), never by the member who wrote the current body (R26.3).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pyfly.container import component, service

from baton_protocol.ids import InvalidTypeIdError, decode, is_typeid
from baton_server.journal.application.api import Journal
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.work.application.ports import Directory, Inbox, PlanQuery, PlanRepository, SearchIndex
from baton_server.work.application.services import require_scope
from baton_server.work.application.views import Person, PlanView, RevisionView
from baton_server.work.domain.ids import is_plan_id, new_human_id
from baton_server.work.domain.imports import ImportedChange, original
from baton_server.work.domain.plans import BODY_LIMIT, Anchor, Plan, PlanKind, PlanState
from baton_server.work.domain.search import plan_document
from baton_server.work.domain.values import parse_enum

REASON_LIMIT = 2_000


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


@service
class PlanService:
    def __init__(self, deps: PlanDeps) -> None:
        self._d = deps

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field_name: str, text: str, limit: int) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=principal.member_id, limit=limit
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
            principal, initiative_id, write=needed is not ProjectRole.VIEWER
        )
        roles = await self._d.portfolio.roles(principal)
        held = [roles[pid] for pid in access.project_ids if pid in roles]
        best = max(held, key=lambda role: {"viewer": 0, "contributor": 1, "maintainer": 2}[role.value])
        if not best.at_least(needed):
            raise Forbidden(f"This needs the {needed.value} role on a member project.")
        return best

    async def role_on(self, principal: Principal, plan: Plan, *, needed: ProjectRole, scope: Scope) -> ProjectRole:
        """The caller's role on the plan's project or initiative (404 invisible, 403 below ``needed``)."""
        return await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=needed,
            scope=scope,
            writable=needed is not ProjectRole.VIEWER,
        )

    async def plan_by_id(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> Plan | None:
        return await self._d.plans.get(org_id, plan_id)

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
        body: str,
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
        stored_body = await self._text(principal, "body", body, BODY_LIMIT)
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
        await self._mention(principal, plan, body)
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
        history: Sequence[ImportedChange] = (),
    ) -> uuid.UUID:
        """One devkit version of a plan, spec or doc (R32.4), in order from v1: the first creates the plan with its
        human id (an unversioned file is found again by its path), a later one revises it when its body or title
        changed, an approved status records the approval devkit gave, and ``supersedes`` marks the older plan.
        Runs in the importer's batch unit; the principal carries trust ``imported``."""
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
        why_text = next((change.why for change in history if change.version == version and change.why), None)
        why = await self._text(principal, "reason", why_text, REASON_LIMIT) if why_text else None
        provenance = original(created_at, original_member)
        if found is None:
            # Version 1 needs no reason (plan_revisions_reason_ck, D233), but an imported plan still gets one: the
            # devkit version it came from, when its devkit history gives none.
            why = why or await self._text(principal, "reason", f"devkit version {version}", REASON_LIMIT)
            plan, revision, events = Plan.create(
                id=uuid7(),
                org_id=org_id,
                human_id=human_id or new_human_id("plan", now),
                kind=parse_enum(PlanKind, kind, "/kind"),
                project_id=project_id,
                initiative_id=initiative_id,
                title=title,
                body=await self._text(principal, "body", body, BODY_LIMIT),
                reason=why,
                member_id=original_member or principal.member_id,
                now=now,
                path_hint=path,
                imported=True,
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
                    plan.body if body == plan.body.text else await self._text(principal, "body", body, BODY_LIMIT)
                )
                reason = why or await self._text(principal, "reason", f"devkit version {version}", REASON_LIMIT)
                revision, events = plan.revise(
                    body=stored_body,
                    reason=reason,
                    title=title,
                    based_on=stored,
                    member_id=original_member or principal.member_id,
                    now=now,
                )
                events = [dataclasses.replace(events[0], payload={**events[0].payload, **provenance})]
                await self._d.plans.save(
                    plan, based_on=stored, revision=dataclasses.replace(revision, attribution=principal.attribution())
                )
                stored = plan.version
        if chosen_status is PlanState.APPROVED and plan.state is PlanState.DRAFT and self._d.approvals is not None:
            approval_id = await self._d.approvals.record_plan_approval(
                principal, plan_id=plan.id, human_id=plan.human_id, version=plan.version, project_id=plan.project_id
            )
            revision, approved = plan.record_imported_approval(
                approver=original_member, approval_id=approval_id, now=now
            )
            events += [dataclasses.replace(approved[0], payload={**approved[0].payload, **provenance})]
            await self._d.plans.save(
                plan, based_on=stored, revision=dataclasses.replace(revision, attribution=principal.attribution())
            )
        await self._d.search.upsert(org_id, plan_document(plan))
        await self._record(principal, plan, events)
        if supersedes is not None:
            await self._import_supersede(principal, supersedes, plan, provenance)
        return plan.id

    async def _import_supersede(
        self, principal: Principal, older_ref: str, by: Plan, provenance: dict[str, object]
    ) -> None:
        older = await self._d.plans.get_by_human_id(principal.org_id, older_ref)
        if older is None or older.state is PlanState.SUPERSEDED or older.id == by.id or older.kind is PlanKind.DOC:
            return
        reason = await self._text(principal, "reason", f"Superseded by {by.human_id} in devkit", REASON_LIMIT)
        events = older.supersede(by_plan_id=by.id, reason=reason)
        await self._d.plans.save(older, based_on=older.version, revision=None)
        await self._record(
            principal, older, [dataclasses.replace(events[0], payload={**events[0].payload, **provenance})]
        )

    async def plan(self, principal: Principal, ref: str, *, version: int | None = None) -> PlanView:
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        if version is None or version == plan.version:
            return await self._view(principal, plan)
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
    ) -> Page[PlanView]:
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
        page = await self._d.plans.list(principal.org_id, query, PageRequest.of(limit, cursor))
        return Page([await self._view(principal, plan) for plan in page.items], page.next_cursor)

    async def revise_plan(
        self, principal: Principal, ref: str, *, body: str, title: str | None, reason: str, based_on: int | None
    ) -> PlanView:
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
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
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None
    ) -> Page[RevisionView]:
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        page = await self._d.plans.revisions(principal.org_id, plan.id, PageRequest.of(limit, cursor))
        ids: set[uuid.UUID | None] = {r.member_id for r in page.items} | {
            r.reason.author_member_id for r in page.items if r.reason
        }
        people = await self._people(principal.org_id, ids)
        return Page([RevisionView(revision, people) for revision in page.items], page.next_cursor)

    async def _may_approve(self, principal: Principal, plan: Plan, role: ProjectRole) -> bool:
        policy = (await self._d.portfolio.effective_policy(principal.org_id, plan.project_id)).values
        approvals: dict[str, Any] = dict(policy.get("approvals", {}))
        needed = (
            ProjectRole.CONTRIBUTOR if approvals.get("plan_approvers") == "contributors" else ProjectRole.MAINTAINER
        )
        if principal.agent_id is not None and "plan" not in approvals.get("agent_approvals_for", []):
            return False
        return role.at_least(needed)

    async def approve_plan(self, principal: Principal, ref: str, *, version: int, reason: str | None) -> PlanView:
        plan = await self.resolve_plan(principal.org_id, ref)
        role = await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.PLANS,
            writable=True,
        )
        if principal.member_id is None:
            raise Forbidden("A person approves a plan.")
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
            approver_may_approve=await self._may_approve(principal, plan, role),
            reason=why,
            now=await self._d.clock.now(),
            approval_id=approval_id,
        )
        revision = dataclasses.replace(revision, attribution=principal.attribution())
        await self._d.plans.save(plan, based_on=stored, revision=revision)
        await self._record(principal, plan, events)
        return await self._view(principal, plan)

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
        await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=ProjectRole.MAINTAINER,
            scope=Scope.PLANS,
            writable=True,
        )
        successor = await self.resolve_plan(principal.org_id, by)
        await self._role(
            principal,
            project_id=successor.project_id,
            initiative_id=successor.initiative_id,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored = plan.version
        events = plan.supersede(by_plan_id=successor.id, reason=why, moved_items=moved_items, moved_runs=moved_runs)
        await self._d.plans.save(plan, based_on=stored, revision=None)
        await self._record(principal, plan, events)
        return await self._view(principal, plan)

    async def anchors(self, principal: Principal, ref: str) -> tuple[Plan, list[Anchor]]:
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=ProjectRole.VIEWER,
            scope=Scope.READ,
        )
        return plan, sorted(plan.anchors.values(), key=lambda anchor: (anchor.first_version, anchor.anchor))

    async def verify_body(self, principal: Principal, ref: str, *, sha256: str) -> BodyCheck:
        """devkit's copy of the body against the recorded hash; drift is journaled (R26.6)."""
        plan = await self.resolve_plan(principal.org_id, ref)
        await self._role(
            principal,
            project_id=plan.project_id,
            initiative_id=plan.initiative_id,
            needed=ProjectRole.VIEWER,
            scope=Scope.PLANS,
        )
        events = plan.check_body(sha256)
        await self._record(principal, plan, events)
        return BodyCheck(not events, plan.sha256, plan.version)
