"""The portfolio's records as the contract writes them (``Project``, ``ProjectResolution``, ``SourceBinding``,
``ProjectGrant``, ``Note``, ``NoteSection``, ``Policy``, ``DeliveryPolicy``, ``Initiative``, ``Workstream``,
``InitiativeContract``, ``Risk``), shared by REST and MCP.

Each answer reads the references it names in one batch (``References.book``) and the project keys it names in
one more; free text comes as ``AuthoredText`` with the frame agents receive.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.milestones import MilestoneService, MilestoneView
from baton_server.portfolio.application.moves import PersonWork
from baton_server.portfolio.application.ports import BoundSource, NoteFacts
from baton_server.portfolio.application.services import (
    InitiativeView,
    NoteView,
    PolicyView,
    PortfolioService,
    ProjectView,
    Resolution,
)
from baton_server.portfolio.application.sources import CorpusListing
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.corpus import CorpusEntry, DocumentAlias
from baton_server.portfolio.domain.delivery import DeliveryPolicy
from baton_server.portfolio.domain.initiatives import InitiativeContract, Risk, Workstream
from baton_server.portfolio.domain.milestones import Milestone
from baton_server.portfolio.domain.notes import InitiativeSection, NoteSection
from baton_server.portfolio.domain.policies import PolicyVersion
from baton_server.portfolio.domain.projects import Project, ProjectStatus
from baton_server.portfolio.domain.sources import Source
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame

type Body = dict[str, Any]

TEXT_LIMIT = 50_000


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def _authored(text: TextField | None, book: ReferenceBook) -> Body | None:
    if text is None:
        return None
    author = book.member(text.author_member_id)
    name = str(author["display_name"]) if author is not None else "unknown"
    return {"text": text.text, "author": author, "framed": frame(text.text, name, None, TEXT_LIMIT)}


def _authors(texts: Iterable[TextField | None]) -> list[uuid.UUID]:
    return [text.author_member_id for text in texts if text is not None and text.author_member_id is not None]


def generated_body(facts: NoteFacts) -> Body:
    return {
        "places": [dict(place) for place in facts.places],
        "branches": list(facts.branches),
        "open_items": facts.open_items,
        "now_items": facts.now_items,
        "live_sessions": facts.live_sessions,
        "active_claims": facts.active_claims,
        "latest_commits": list(facts.latest_commits),
    }


def project_body(
    view: ProjectView,
    *,
    next_milestone: Milestone | None = None,
    team_leads: Sequence[Body] = (),
    archived: Body | None = None,
) -> Body:
    """``Project``: its settings, ``next_milestone`` (whose name ``milestone`` keeps for v1 clients), the owning
    team's leads and how it was archived; the batch reads are ``PortfolioBodies.projects``'."""
    project = view.project
    return {
        "id": encode("prj", project.id),
        "key": project.key,
        "name": project.name,
        "team": {"id": encode("team", project.team_id), "name": view.team_name or ""},
        "visibility": project.visibility.value,
        "status": project.status.value,
        "priority": project.priority.value,
        "milestone": next_milestone.name if next_milestone is not None else project.milestone,
        "due_date": project.due_date.isoformat() if project.due_date is not None else None,
        "tags": list(project.tags),
        "stack": list(project.stack),
        "commands": dict(project.commands),
        "remote_url": project.remote_url,
        "default_branch": project.default_branch,
        "your_role": view.role.value,
        "imported": project.imported,
        "created_at": format_time(project.created_at),
        "version": project.version,
        "time_zone": project.time_zone,
        "default_item_type": project.default_item_type,
        "open_to_take_default": project.open_to_take_default,
        "next_milestone": milestone_ref(next_milestone) if next_milestone is not None else None,
        "team_leads": list(team_leads),
        "archived": archived,
    }


def _archived(project: Project, book: ReferenceBook) -> Body | None:
    """How an archived project was archived: when, by whom, why and the status it returns to (R58.4)."""
    at, by = project.archived_at, project.archived_by
    if not project.archived or at is None or by is None:
        return None
    return {
        "at": format_time(at),
        "by": book.attribution(by, at),
        "reason": _authored(project.archived_reason, book) or {"text": "", "author": None},
        "from_status": (project.archived_from_status or ProjectStatus.ACTIVE).value,
    }


def source_body(source: Source) -> Body:
    return {
        "id": encode("src", source.id),
        "kind": source.kind.value,
        "normalized_url": source.normalized_url,
        "display_url": source.display_url,
        "provider": source.provider.value,
        "path_case": source.path_case.value,
        "base_uri": source.base_uri,
        "corpus_version": source.corpus_version,
    }


def binding_body(bound: BoundSource) -> Body:
    source = bound.source
    return {
        "id": encode("bnd", bound.binding.id),
        "project": encode("prj", bound.binding.project_id),
        "source": source_body(source),
        "path_prefix": bound.binding.path_prefix,
        "created_at": format_time(bound.binding.created_at),
    }


def delivery_body(policy: DeliveryPolicy, book: ReferenceBook | None = None) -> Body:
    body: Body = {
        "scope": {"project": _id("prj", policy.project_id), "initiative": _id("ini", policy.initiative_id)},
        "version": policy.version,
        "document": dict(policy.document),
        "sha256": policy.sha256,
        "imported": policy.imported,
        "created_at": format_time(policy.created_at),
    }
    if policy.reason is not None and book is not None:
        body["reason"] = _authored(policy.reason, book)
    return body


@service
class PortfolioBodies:
    def __init__(
        self, references: References, portfolio: PortfolioService, milestones: MilestoneService | None = None
    ) -> None:
        self._references = references
        self._portfolio = portfolio
        self._milestones = milestones

    # -- projects ------------------------------------------------------------------------------------------------

    async def project(self, view: ProjectView, moment: AsOf | None = None) -> Body:
        return (await self.projects(view.project.org_id, [view], moment))[0]

    async def projects(self, org_id: uuid.UUID, views: Sequence[ProjectView], moment: AsOf | None = None) -> list[Body]:
        """``Project`` bodies of a page in three batch reads: the next open milestones (as of ``moment`` when it is
        given), the owning teams' leads, and the references the leads and the archives name."""
        if not views:
            return []
        ids = [view.project.id for view in views]
        nexts = await self._milestones.next_open(org_id, ids, moment=moment) if self._milestones is not None else {}
        leads = await self._portfolio.team_leads(org_id, {view.project.team_id for view in views})
        archives = [view.project for view in views if view.project.archived]
        book = await self._references.book(
            org_id,
            attributions=[p.archived_by for p in archives if p.archived_by is not None],
            members=[m for team in leads.values() for m in team] + _authors(p.archived_reason for p in archives),
        )
        return [
            project_body(
                view,
                next_milestone=nexts.get(view.project.id),
                team_leads=[ref for m in leads.get(view.project.team_id, ()) if (ref := book.member(m)) is not None],
                archived=_archived(view.project, book),
            )
            for view in views
        ]

    async def milestones(self, org_id: uuid.UUID, views: list[MilestoneView]) -> list[Body]:
        """``Milestone`` bodies: the counts cover the items the reader may see (R58.5)."""
        authors = [v.milestone.description.author_member_id for v in views if v.milestone.description]
        book = await self._references.book(org_id, members=[a for a in authors if a is not None])
        bodies: list[Body] = []
        for view in views:
            milestone, counts = view.milestone, view.counts
            bodies.append(
                {
                    "id": encode("mst", milestone.id),
                    "project": {"id": encode("prj", milestone.project_id), "key": view.project_key},
                    "name": milestone.name,
                    "description": _authored(milestone.description, book),
                    "due_date": milestone.due_date.isoformat() if milestone.due_date is not None else None,
                    "state": milestone.state.value,
                    "items_done": counts.done if counts is not None else 0,
                    "items_total": counts.total if counts is not None else 0,
                    "open_by_state": {
                        state: number
                        for state, number in (counts.open_by_state.items() if counts is not None else ())
                        if state in ("backlog", "ready", "in_progress", "blocked", "in_review")
                    },
                    "overdue_items": counts.overdue if counts is not None else 0,
                    "closed_at": format_time(milestone.closed_at) if milestone.closed_at is not None else None,
                    "created_at": format_time(milestone.created_at),
                    "version": milestone.version,
                }
            )
        return bodies

    async def milestone(self, org_id: uuid.UUID, view: MilestoneView) -> Body:
        return (await self.milestones(org_id, [view]))[0]

    async def work_to_hand_over(self, org_id: uuid.UUID, people: Sequence[PersonWork]) -> Body:
        """``WorkToHandOver``: each person in name order (the id last) with their open work."""
        book = await self._references.book(org_id, members=[row.member_id for row in people])
        rows: list[tuple[str, str, Body]] = []
        for row in people:
            member = book.member(row.member_id) or {
                "id": encode("mbr", row.member_id),
                "display_name": "former member",
                "former": True,
            }
            body: Body = {
                "member": member,
                "items": list(row.items),
                "locks": list(row.locks),
                "claims": [encode("clm", claim) for claim in row.claims],
                "parked_claims": [encode("clm", claim) for claim in row.parked_claims],
                "running_steps": [encode("stp", step) for step in row.running_steps],
                "take_requests": [encode("req", request) for request in row.take_requests],
            }
            rows.append((str(member["display_name"]).casefold(), str(row.member_id), body))
        return {"people": [body for _, _, body in sorted(rows, key=lambda r: (r[0], r[1]))]}

    async def project_page(self, org_id: uuid.UUID, page: Page[ProjectView]) -> Body:
        return {"items": await self.projects(org_id, list(page.items)), "next_cursor": page.next_cursor}

    async def resolution(self, found: Resolution) -> Body:
        body: Body = {
            "project": await self.project(found.project) if found.project is not None else None,
            "coordinated": found.coordinated,
        }
        if found.source is not None:
            source = found.source
            body["source"] = {
                "id": encode("src", source.id),
                "kind": source.kind.value,
                "normalized_url": source.normalized_url,
                "display_url": source.display_url,
            }
            body["binding"] = binding_body(BoundSource(found.binding, source)) if found.binding is not None else None
        return body

    @staticmethod
    def bindings(bound: Sequence[BoundSource]) -> list[Body]:
        return [binding_body(item) for item in bound]

    async def grants(self, org_id: uuid.UUID, grants: Sequence[ProjectGrant]) -> list[Body]:
        """``ProjectGrant`` bodies with the reason of each grant's latest change (null when none was kept)."""
        book = await self._references.book(
            org_id,
            members=[g.member_id for g in grants] + [g.granted_by for g in grants] + _authors(g.reason for g in grants),
        )
        bodies: list[Body] = []
        for grant in grants:
            member = book.member(grant.member_id)
            if member is None:
                continue
            body: Body = {
                "member": member,
                "role": grant.role.value,
                "granted_at": format_time(grant.granted_at),
                "reason": _authored(grant.reason, book),
            }
            granted_by = book.member(grant.granted_by)
            if granted_by is not None:
                body["granted_by"] = granted_by
            bodies.append(body)
        return bodies

    # -- the note and the policies -------------------------------------------------------------------------------

    async def note(self, org_id: uuid.UUID, view: NoteView) -> Body:
        book = await self._references.book(
            org_id,
            attributions=[s.updated_by for s in view.sections if s.updated_by is not None],
            members=_authors(s.text for s in view.sections),
        )
        return {
            "project": encode("prj", view.project_id),
            "sections": [self._section(section, book) for section in view.sections],
            "generated": generated_body(view.facts),
        }

    async def section(self, section: NoteSection | InitiativeSection) -> Body:
        attributions = [section.updated_by] if section.updated_by is not None else []
        book = await self._references.book(section.org_id, attributions=attributions, members=_authors([section.text]))
        return self._section(section, book)

    @staticmethod
    def _section(section: NoteSection | InitiativeSection, book: ReferenceBook) -> Body:
        text = _authored(section.text, book)
        body: Body = {"section": section.section.value}
        if section.title is not None:
            body["title"] = section.title
        body.update(
            {
                "text": text,
                "version": section.version,
                "updated_at": format_time(section.updated_at),
                "updated_by": book.attribution(section.updated_by, section.updated_at)
                if section.updated_by is not None
                else None,
            }
        )
        return body

    async def policy(self, org_id: uuid.UUID, view: PolicyView) -> Body:
        version = view.version
        book = await self._references.book(
            org_id,
            attributions=[version.created_by] if version.created_by is not None else [],
            members=_authors([version.reason]),
        )
        return self._policy(view.project_id, version, view.effective, view.overrides, book)

    async def policy_page(self, org_id: uuid.UUID, project_id: uuid.UUID, page: Page[PolicyVersion]) -> Body:
        book = await self._references.book(
            org_id,
            attributions=[v.created_by for v in page.items if v.created_by is not None],
            members=_authors(v.reason for v in page.items),
        )
        effective = (await self._portfolio.effective_policy(org_id, project_id)).values
        items = [self._policy(project_id, v, effective, sorted(v.document), book) for v in page.items]
        return {"items": items, "next_cursor": page.next_cursor}

    @staticmethod
    def _policy(
        project_id: uuid.UUID | None,
        version: PolicyVersion,
        effective: dict[str, Any],
        overrides: Sequence[str],
        book: ReferenceBook,
    ) -> Body:
        body: Body = {
            "project": _id("prj", project_id),
            "version": version.version,
            "document": dict(version.document) if project_id is None else {**effective, **version.document},
            "effective": dict(effective),
            "overrides": list(overrides),
            "created_at": format_time(version.created_at),
        }
        if version.reason is not None:
            body["reason"] = _authored(version.reason, book)
        if version.created_by is not None:
            body["created_by"] = book.attribution(version.created_by, version.created_at)
        return body

    async def delivery(self, policy: DeliveryPolicy) -> Body:
        book = await self._references.book(policy.org_id, members=_authors([policy.reason]))
        return delivery_body(policy, book)

    # -- initiatives ---------------------------------------------------------------------------------------------

    async def initiatives(self, org_id: uuid.UUID, views: Sequence[InitiativeView]) -> list[Body]:
        texts: list[TextField | None] = []
        members: list[uuid.UUID] = []
        writers: list[Attribution] = []
        project_ids: set[uuid.UUID] = set()
        for view in views:
            initiative = view.initiative
            texts += [initiative.goal, initiative.scope_in, initiative.scope_out, initiative.current_state]
            texts += [w.next_step for w in view.workstreams] + [c.description for c in view.contracts]
            texts += [r.mitigation for r in view.risks] + [s.text for s in view.sections]
            members += [w.owner_member_id for w in view.workstreams if w.owner_member_id is not None]
            writers += [s.updated_by for s in view.sections if s.updated_by is not None]
            project_ids |= {w.project_id for w in view.workstreams}
        book = await self._references.book(org_id, members=members + _authors(texts), attributions=writers)
        keys = {p.id: p.key for p in (await self._portfolio.projects_by_id(org_id, project_ids)).values()}
        return [self._initiative(view, book, keys) for view in views]

    async def initiative(self, view: InitiativeView) -> Body:
        return (await self.initiatives(view.initiative.org_id, [view]))[0]

    async def initiative_page(self, org_id: uuid.UUID, page: Page[InitiativeView]) -> Body:
        return {"items": await self.initiatives(org_id, page.items), "next_cursor": page.next_cursor}

    def _initiative(self, view: InitiativeView, book: ReferenceBook, keys: dict[uuid.UUID, str]) -> Body:
        initiative = view.initiative
        body: Body = {
            "id": encode("ini", initiative.id),
            "slug": initiative.slug,
            "name": initiative.name,
            "status": initiative.status.value,
            "goal": _authored(initiative.goal, book),
            "scope_in": _authored(initiative.scope_in, book),
            "scope_out": _authored(initiative.scope_out, book),
            "current_state": _authored(initiative.current_state, book),
            "workstreams": [self._workstream(w, book, keys) for w in view.workstreams if w.project_id in keys],
            "contracts": [self._contract(c, book) for c in view.contracts],
            "risks": [self._risk(r, book) for r in view.risks],
            "sections": [self._section(section, book) for section in view.sections],
            "your_role": "member" if view.member else "viewer",
            "version": initiative.version,
        }
        if view.progress is not None:
            body["progress"] = {"items_open": view.progress.items_open, "items_done": view.progress.items_done}
        return body

    async def workstream(self, workstream: Workstream) -> Body:
        book = await self._references.book(
            workstream.org_id,
            members=([workstream.owner_member_id] if workstream.owner_member_id else [])
            + _authors([workstream.next_step]),
        )
        found = await self._portfolio.projects_by_id(workstream.org_id, [workstream.project_id])
        return self._workstream(workstream, book, {p.id: p.key for p in found.values()})

    @staticmethod
    def _workstream(workstream: Workstream, book: ReferenceBook, keys: dict[uuid.UUID, str]) -> Body:
        return {
            "project": {"id": encode("prj", workstream.project_id), "key": keys[workstream.project_id]},
            "owner": book.member(workstream.owner_member_id),
            "state": workstream.state.value,
            "next_step": _authored(workstream.next_step, book),
            "version": workstream.version,
        }

    async def contract(self, contract: InitiativeContract) -> Body:
        book = await self._references.book(contract.org_id, members=_authors([contract.description]))
        return self._contract(contract, book)

    @staticmethod
    def _contract(contract: InitiativeContract, book: ReferenceBook) -> Body:
        return {
            "id": encode("icn", contract.id),
            "kind": contract.kind.value,
            "name": contract.name,
            "version_label": contract.version_label,
            "owner_project": encode("prj", contract.owner_project_id),
            "description": _authored(contract.description, book),
            "version": contract.version,
        }

    async def risk(self, risk: Risk) -> Body:
        book = await self._references.book(risk.org_id, members=_authors([risk.mitigation]))
        return risk_body(risk, book)

    @staticmethod
    def _risk(risk: Risk, book: ReferenceBook) -> Body:
        return risk_body(risk, book)

    # -- research corpora and document aliases -------------------------------------------------------------------

    @staticmethod
    def _entry(entry: CorpusEntry, book: ReferenceBook) -> Body:
        return {
            "id": encode("cpe", entry.id),
            "uri": entry.uri,
            "result": _id("res", entry.result_id),
            "title": entry.title,
            "retrieved_at": format_time(entry.retrieved_at),
            "added_in_version": entry.added_in_version,
            "removed_in_version": entry.removed_in_version,
            "added_by": book.attribution(entry.added_by, entry.added_at),
            "added_at": format_time(entry.added_at),
        }

    async def corpus_entry(self, entry: CorpusEntry) -> Body:
        book = await self._references.book(entry.org_id, attributions=[entry.added_by])
        return self._entry(entry, book)

    async def corpus_page(self, org_id: uuid.UUID, listing: CorpusListing) -> Body:
        book = await self._references.book(org_id, attributions=[entry.added_by for entry in listing.page.items])
        return {
            "items": [self._entry(entry, book) for entry in listing.page.items],
            "corpus_version": listing.version,
            "next_cursor": listing.page.next_cursor,
        }

    @staticmethod
    def _alias(alias: DocumentAlias, book: ReferenceBook) -> Body:
        return {
            "id": encode("dal", alias.id),
            "source": encode("src", alias.source_id),
            "uri": alias.uri_key,
            "provider_id": alias.provider_id,
            "reported_by": book.attribution(alias.reported_by, alias.created_at),
            "created_at": format_time(alias.created_at),
        }

    async def alias(self, alias: DocumentAlias) -> Body:
        return self._alias(alias, await self._references.book(alias.org_id, attributions=[alias.reported_by]))

    async def alias_page(self, org_id: uuid.UUID, page: Page[DocumentAlias]) -> Body:
        book = await self._references.book(org_id, attributions=[alias.reported_by for alias in page.items])
        return {"items": [self._alias(alias, book) for alias in page.items], "next_cursor": page.next_cursor}


def risk_authors(risks: Iterable[Risk]) -> list[uuid.UUID]:
    """The authors a page of risks names, for its ``References.book``."""
    return _authors(risk.mitigation for risk in risks)


def risk_body(risk: Risk, book: ReferenceBook) -> Body:
    return {
        "id": encode("rsk", risk.id),
        "title": risk.title,
        "likelihood": risk.likelihood.value,
        "impact": risk.impact.value,
        "status": risk.status.value,
        "mitigation": _authored(risk.mitigation, book),
        "version": risk.version,
    }


def milestone_ref(milestone: Milestone) -> dict[str, Any]:
    """``MilestoneRef``: id, name, due date and state."""
    return {
        "id": encode("mst", milestone.id),
        "name": milestone.name,
        "due_date": milestone.due_date.isoformat() if milestone.due_date is not None else None,
        "state": milestone.state.value,
    }
