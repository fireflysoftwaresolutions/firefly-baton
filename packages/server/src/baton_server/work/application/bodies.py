"""The work context's records as the contract writes them (``WorkItem``, ``Comment``, ``Label``, ``Dependency``,
``ChangelogEntry``, ``Plan``, ``PlanRevision``, ``PlanAnchor``, ``SearchHit``, the reconcile and merge reports),
shared by REST and MCP.

Each answer reads the references it names in one batch (``References.book``); a lock's lease answers its seconds
remaining from database time; free text comes as ``AuthoredText`` with the frame agents receive.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import decode, encode
from baton_server.shared.kernel.assignment import ChangeWarning, Holder
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame, sanitize_inline
from baton_server.shared.kernel.work_units import UnitRoles, item_work_unit, step_work_unit
from baton_server.work.application.board import BoardScope, BoardView
from baton_server.work.application.distribution import Applied, Preview
from baton_server.work.application.plan_work import PlanWorkView
from baton_server.work.application.plans import BodyCheck
from baton_server.work.application.ports import (
    BoardScopeKind,
    DependencyRow,
    ItemProgress,
    RunStep,
    SearchHit,
    WipLimit,
    WorkItemRepository,
)
from baton_server.work.application.views import (
    AssignedStep,
    AssignmentPage,
    ChangelogLine,
    CommentView,
    Dependencies,
    ItemPage,
    ItemView,
    MergeResult,
    PlanView,
    ReconcileReport,
    RevisionView,
    StepFacts,
)
from baton_server.work.domain.board import COLUMN_LABELS
from baton_server.work.domain.items import ItemEvent, WorkItem
from baton_server.work.domain.labels import Label
from baton_server.work.domain.plans import Anchor, Plan
from baton_server.work.domain.search import DocumentKind

type Body = dict[str, Any]

TEXT_LIMIT = 20_000
COMMENT_LIMIT = 10_000
PLAN_LIMIT = 200_000
REASON_LIMIT = 2_000
_HIT_PREFIX = {
    DocumentKind.PLAN: "pln",
    DocumentKind.LESSON: "lsn",
    DocumentKind.COMMENT: "cmt",
    DocumentKind.INITIATIVE: "ini",
}


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def _time(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def authored(text: TextField, book: ReferenceBook, limit: int) -> Body:
    author = book.member(text.author_member_id)
    name = str(author["display_name"]) if author is not None else "unknown"
    return {"text": text.text, "author": author, "framed": frame(text.text, name, None, limit)}


def assignee_ref(holder: Holder, book: ReferenceBook, team_names: Mapping[uuid.UUID, str]) -> Body:
    """``AssigneeRef``: who holds a role, the person first on an agent (R46.5)."""
    team = holder.team_id
    return {
        "kind": holder.kind.value,
        "member": book.member(holder.member_id),
        "team": {"id": encode("team", team), "name": team_names.get(team, "")} if team is not None else None,
        "agent": book.agent(holder.agent_id),
    }


_TYPED_NOT_NULL = ("event", "from", "to", "changed", "over_capacity", "wip")
"""``ChangelogChange`` fields a payload may record as null that the contract types without null: left out."""


def _changelog_change(line: ChangelogLine, book: ReferenceBook) -> Body:
    """``ChangelogChange``: the payload as the journal recorded it, without the nulls of fields typed otherwise, and
    for an assignment the responsible before and after (null when nobody was)."""
    change = {key: value for key, value in line.change.items() if value is not None or key not in _TYPED_NOT_NULL}
    if line.type in ("item.assigned", "item.delegated"):
        change["assignee_from"] = (
            assignee_ref(line.assignee_from, book, line.team_names) if line.assignee_from is not None else None
        )
        change["assignee_to"] = (
            assignee_ref(line.assignee_to, book, line.team_names) if line.assignee_to is not None else None
        )
    return change


def _ordered(holders: Iterable[Holder]) -> list[Holder]:
    """Roles in a stable order: by kind, then id."""
    return sorted(holders, key=lambda holder: (holder.kind.value, str(holder.id)))


def _authors(texts: Iterable[TextField | None]) -> list[uuid.UUID]:
    return [text.author_member_id for text in texts if text is not None and text.author_member_id is not None]


def dependency_body(row: DependencyRow) -> Body:
    return {
        "blocker": row.blocker_human_id,
        "blocked": row.blocked_human_id,
        "blocker_state": row.blocker_state.value,
        "created_at": format_time(row.created_at),
    }


def label_body(label: Label) -> Body:
    return {"id": encode("lbl", label.id), "name": label.name, "color": label.color}


def anchor_body(plan: Plan, anchor: Anchor) -> Body:
    return {
        "anchor": anchor.anchor,
        "ref": f"plan:{plan.human_id}#{anchor.anchor}",
        "heading": anchor.heading,
        "first_version": anchor.first_version,
        "last_version": anchor.last_version,
    }


def reconcile_body(report: ReconcileReport) -> Body:
    return {
        "project": encode("prj", report.project_id),
        "in_progress_without_lock": list(report.in_progress_without_lock),
        "open_on_merged_branch": [
            {"item": row.human_id, "branch": row.branch, "merge_commit": row.merge_commit}
            for row in report.open_on_merged_branch
        ],
        "duplicates": [list(group) for group in report.duplicates],
    }


def merge_body(result: MergeResult) -> Body:
    return {"items_closed": list(result.items_closed), "results": [encode("res", r) for r in result.results]}


def body_check_body(check: BodyCheck) -> Body:
    return {"matches": check.matches, "recorded_sha256": check.recorded_sha256, "version": check.version}


def _original_actor(book: ReferenceBook, member_id: uuid.UUID | None) -> str | None:
    """An imported entry's original devkit author as the reader may see them: the member or import placeholder
    the import mapped it to, by display name (a pseudonym after erasure); never stored in the entry (G-2)."""
    member = book.member(member_id)
    return str(member["display_name"]) if member is not None else None


@service
class WorkBodies:
    def __init__(
        self,
        references: References,
        items: WorkItemRepository,
        progress: ItemProgress | None = None,
    ) -> None:
        self._references = references
        self._items = items
        self._progress = progress

    # -- items ---------------------------------------------------------------------------------------------------

    async def items(self, org_id: uuid.UUID, views: Sequence[ItemView]) -> list[Body]:
        members: list[uuid.UUID] = []
        agents: list[uuid.UUID] = []
        for view in views:
            item = view.item
            members += [
                m
                for m in (item.assignee_member_id, item.closed_by_member_id, item.accountable_member_id)
                if m is not None
            ]
            members += [view.lock.holder_member_id] if view.lock is not None else []
            members += _authors([*item.description.values(), *(c.text for c in item.criteria)])
            members += [h.member_id for h in (*item.consulted, *item.informed) if h.member_id is not None]
            agents += [item.assignee_agent_id] if item.assignee_agent_id is not None else []
            agents += [h.agent_id for h in (*item.consulted, *item.informed) if h.agent_id is not None]
        book = await self._references.book(org_id, members=members, agents=agents)
        return [self._item(view, book) for view in views]

    async def item(self, view: ItemView) -> Body:
        return (await self.items(view.item.org_id, [view]))[0]

    async def units(
        self, org_id: uuid.UUID, views: Sequence[ItemView], *, type_names: Mapping[str, str] | None = None
    ) -> list[Body]:
        """The contract's ``WorkUnit`` bodies of items (Who does what, a take's answer, a distribution, My work); with
        ``type_names``, each names its type and the step members, which an item leaves null."""
        members = [
            m
            for view in views
            for m in (
                view.item.assignee_member_id,
                view.item.accountable_member_id,
                *(h.member_id for h in (*view.item.consulted, *view.item.informed)),
            )
            if m is not None
        ]
        agents = [
            a
            for view in views
            for a in (view.item.assignee_agent_id, *(h.agent_id for h in (*view.item.consulted, *view.item.informed)))
            if a is not None
        ]
        book = await self._references.book(org_id, members=members, agents=agents)
        return [self._unit(view, book, type_names) for view in views]

    @staticmethod
    def _unit(view: ItemView, book: ReferenceBook, type_names: Mapping[str, str] | None = None) -> Body:
        item = view.item
        responsible = item.responsible
        key = item.type.value
        return item_work_unit(
            human_id=item.human_id,
            title=item.title,
            project_id=item.project_id,
            plan=view.plan[0] if view.plan is not None else None,
            state=item.state.value,
            roles=UnitRoles(
                responsible=assignee_ref(responsible, book, view.team_names) if responsible is not None else None,
                accountable=book.member(item.accountable_member_id),
                consulted=[assignee_ref(h, book, view.team_names) for h in _ordered(item.consulted)],
                informed=[assignee_ref(h, book, view.team_names) for h in _ordered(item.informed)],
            ),
            due_date=item.due_date,
            overdue=view.overdue,
            milestone=view.milestone,
            capability=item.capability,
            estimate_minutes=item.estimate_minutes,
            take_requests_open=view.take_requests_open,
            version=item.version,
            item_type=(key, type_names.get(key) or key) if type_names is not None else None,
        )

    async def assignments(self, org_id: uuid.UUID, page: AssignmentPage) -> Body:
        """``WorkUnitPage`` of My work: the page's units in My work's order as ``WorkUnit`` bodies, every item with its
        type and every step with its item, its run's goal and what it waits for, and the counts (null but on the
        first page of the default read)."""
        views = [unit for unit in page.units if isinstance(unit, ItemView)]
        assigned = [unit for unit in page.units if isinstance(unit, AssignedStep)]
        steps = [unit.step for unit in assigned]
        holders = [h for s in steps for h in (s.responsible, *s.consulted, *s.informed) if h is not None]
        members = [h.member_id for h in holders if h.member_id is not None]
        members += [s.accountable for s in steps if s.accountable is not None]
        members += _authors([s.goal for s in steps])
        agents = [h.agent_id for h in holders if h.agent_id is not None]
        book = await self._references.book(org_id, members=members, agents=agents)
        items = dict(
            zip(
                [view.item.id for view in views],
                await self.units(org_id, views, type_names=page.type_names),
                strict=True,
            )
        )
        units = [
            items[unit.item.id] if isinstance(unit, ItemView) else _assigned_step_unit(unit, book)
            for unit in page.units
        ]
        counts = page.counts
        return {
            "items": units,
            "next_cursor": page.next_cursor,
            "counts": {
                "items": counts.items,
                "steps": counts.steps,
                "team_items": counts.team_items,
                "team_steps": counts.team_steps,
            }
            if counts is not None
            else None,
        }

    async def plan_work(self, org_id: uuid.UUID, found: PlanWorkView) -> Body:
        """``PlanWork``: the plan, the page of units, its runs and the totals over the whole plan (R26.10)."""
        plan = found.plan.plan
        item_views = [unit.item for unit in found.units.items if unit.item is not None]
        steps = [unit.step for unit in found.units.items if unit.step is not None]
        members = [plan.owner_member_id] if plan.owner_member_id is not None else []
        members += [person.member_id for person in found.load]
        holders = [h for s in steps for h in (s.responsible, *s.consulted, *s.informed) if h is not None]
        members += [h.member_id for h in holders if h.member_id is not None]
        members += [s.accountable for s in steps if s.accountable is not None]
        members += _authors([facts.goal for facts in found.step_facts.values()])
        agents = [h.agent_id for h in holders if h.agent_id is not None]
        book = await self._references.book(org_id, members=members, agents=agents)
        item_bodies = {
            view.item.id: body for view, body in zip(item_views, await self.units(org_id, item_views), strict=True)
        }
        teams = {t: n for view in item_views for t, n in view.team_names.items()}
        units: list[Body] = []
        for unit in found.units.items:
            if unit.item is not None:
                units.append(item_bodies[unit.item.item.id])
            elif unit.step is not None:
                step_id = unit.step.step_id
                units.append(
                    _step_unit(
                        unit.step,
                        plan.human_id,
                        book,
                        teams,
                        found.step_takes.get(step_id, 0),
                        found.step_facts.get(step_id),
                    )
                )
        return {
            "plan": {
                "id": plan.human_id,
                "title": plan.title,
                "owner": book.member(plan.owner_member_id),
                "owner_active": found.owner_active,
                "open_to_take": plan.open_to_take,
            },
            "units": units,
            "runs": [encode("run", run) for run in found.run_ids],
            "totals": {
                "by_state": dict(sorted(found.by_state.items())),
                "unassigned": found.unassigned,
                "overdue": found.overdue,
                "blocked": found.blocked,
                "take_requests_waiting": found.take_requests_waiting,
                "load": [
                    {
                        "person": book.member(person.member_id),
                        "load": {
                            "open": person.open,
                            "capacity": max(1, person.capacity),
                            "remaining_estimate_minutes": None,
                        },
                    }
                    for person in found.load
                    if book.member(person.member_id) is not None
                ],
            },
            "next_cursor": found.units.next_cursor,
        }

    # -- the board ----------------------------------------------------------------------------------------------

    async def board(self, org_id: uuid.UUID, board: BoardView) -> Body:
        """``Board``: columns with their counts and limits, lanes with their cells and first cards (ADR 0045)."""
        views = [card for lane in board.lanes for cell in lane.cells for card in cell.cards]
        members = [m for lane in board.lanes if lane.holder and lane.holder[0] == "mbr" for m in [lane.holder[1]]]
        agents = [a for lane in board.lanes if lane.holder and lane.holder[0] == "agt" for a in [lane.holder[1]]]
        book, cards = await self._cards(org_id, views, board, members=members, agents=agents)
        teams = {t: n for view in views for t, n in view.team_names.items()}
        teams.update({lane.holder[1]: lane.label for lane in board.lanes if lane.holder and lane.holder[0] == "team"})
        lanes: list[Body] = []
        for lane in board.lanes:
            holder = None
            if lane.holder is not None:
                kind, holder_id = lane.holder
                holder = assignee_ref(_lane_holder(kind, holder_id, book), book, teams)
            load = (
                {"open": lane.load[0], "capacity": max(1, lane.load[1]), "remaining_estimate_minutes": None}
                if lane.load
                else None
            )
            lanes.append(
                {
                    "key": lane.wire_key or lane.key,
                    "kind": lane.kind,
                    "label": sanitize_inline(lane.label, 200),
                    "holder": holder,
                    "load": load,
                    "cells": [
                        {
                            "state": cell.state.value,
                            "count": cell.count,
                            "lane_limit": cell.lane_limit,
                            "over_limit": cell.lane_limit is not None and cell.count > cell.lane_limit,
                            "cards": [cards[view.item.id] for view in cell.cards],
                            "next_cursor": cell.next_cursor,
                        }
                        for cell in lane.cells
                    ],
                }
            )
        return {
            "scope": {
                "kind": board.scope.kind,
                "id": _scope_id(board.scope),
                "label": sanitize_inline(board.scope.label, 200),
            },
            "by": board.by.value,
            "columns": [
                {
                    "state": column.state.value,
                    "label": COLUMN_LABELS[column.state],
                    "count": column.count,
                    "limit": column.limit,
                    "over_limit": column.limit is not None and column.count > column.limit,
                    "lane_limit": column.lane_limit,
                }
                for column in board.columns
            ],
            "limits_version": board.limits_version,
            "lanes": lanes,
            "read_only": board.read_only,
            "read_only_reason": board.scope.read_only_reason,
            "lane_moves": board.by.assigns and not board.read_only,
            "generated_at": format_time(board.generated_at),
        }

    async def card_page(
        self, org_id: uuid.UUID, board: BoardView, views: Sequence[ItemView], cursor: str | None
    ) -> Body:
        _, cards = await self._cards(org_id, views, board)
        return {"items": [cards[view.item.id] for view in views], "next_cursor": cursor}

    async def card(
        self, org_id: uuid.UUID, view: ItemView, moves: Sequence[ItemEvent], visible: frozenset[uuid.UUID]
    ) -> Body:
        _, cards = await self._cards(org_id, [view], None, visible=visible, moves={view.item.id: list(moves)})
        return cards[view.item.id]

    async def _cards(
        self,
        org_id: uuid.UUID,
        views: Sequence[ItemView],
        board: BoardView | None,
        *,
        members: Sequence[uuid.UUID] = (),
        agents: Sequence[uuid.UUID] = (),
        visible: frozenset[uuid.UUID] | None = None,
        moves: Mapping[uuid.UUID, list[ItemEvent]] | None = None,
    ) -> tuple[ReferenceBook, dict[uuid.UUID, Body]]:
        """Cards of a page with the references they name, the steps of their runs and the marks of their results,
        each read once for the page."""
        people = list(members) + [
            m
            for view in views
            for m in (
                view.item.assignee_member_id,
                view.lock.holder_member_id if view.lock else None,
                view.take_requested_by,
            )
            if m
        ]
        robots = list(agents) + [view.item.assignee_agent_id for view in views if view.item.assignee_agent_id]
        book = await self._references.book(org_id, members=people, agents=robots)
        if moves is None:
            moves = board.moves if board is not None else {}
        ids = [view.item.id for view in views]
        steps: Mapping[uuid.UUID, tuple[int, int]] = {}
        marks: Mapping[uuid.UUID, Sequence[Mapping[str, Any]]] = {}
        if self._progress is not None and ids:
            readable = (
                visible if visible is not None else (board.visible_projects if board is not None else frozenset())
            )
            steps = await self._progress.item_steps(org_id, ids)
            marks = await self._progress.item_marks(org_id, ids, readable)
        return book, {
            view.item.id: _card(
                view, book, moves.get(view.item.id, []), steps.get(view.item.id), marks.get(view.item.id, ())
            )
            for view in views
        }

    # -- distribution -------------------------------------------------------------------------------------------

    async def distribution_preview(self, org_id: uuid.UUID, preview: Preview) -> Body:
        """``DistributionPreview``: each unit's current and proposed responsible with why, and its candidates."""
        holders = [
            h
            for p in preview.proposals
            for h in (p.unit.responsible, p.proposed, *(c[0] for c in p.candidates))
            if h is not None
        ]
        members = [h.member_id for h in holders if h.member_id is not None]
        members += _authors([facts.goal for facts in preview.step_facts.values()])
        agents = [h.agent_id for h in holders if h.agent_id is not None]
        book = await self._references.book(org_id, members=members, agents=agents)
        item_views = [p.unit.item for p in preview.proposals if p.unit.item is not None]
        bodies = dict(zip([v.item.id for v in item_views], await self.units(org_id, item_views), strict=True))
        teams = {t: n for view in item_views for t, n in view.team_names.items()}
        plan = preview.plan
        units: list[Body] = []
        for proposal in preview.proposals:
            unit = proposal.unit
            if unit.item is not None:
                unit_body = bodies[unit.item.item.id]
            elif unit.step is not None:
                unit_body = _step_unit(
                    unit.step, plan.human_id, book, teams, 0, preview.step_facts.get(unit.step.step_id)
                )
            else:
                continue
            units.append(
                {
                    "unit": unit_body,
                    "current": assignee_ref(unit.responsible, book, teams) if unit.responsible is not None else None,
                    "proposed": assignee_ref(proposal.proposed, book, teams) if proposal.proposed is not None else None,
                    "why": sanitize_inline(proposal.why, 300),
                    "offered": proposal.offered,
                    "candidates": [
                        {
                            "holder": assignee_ref(holder, book, teams),
                            "free_capacity": free,
                            "load": {
                                "open": open_units,
                                "capacity": max(1, capacity),
                                "remaining_estimate_minutes": None,
                            },
                        }
                        for holder, free, open_units, capacity in proposal.candidates
                    ],
                }
            )
        return {
            "plan": plan.human_id,
            "basis": {
                "position": max(1, preview.position),
                "by": list(preview.by),
                "reassign_not_started": preview.reassign_not_started,
                "inputs_sha256": preview.inputs_sha256,
            },
            "units": units,
            "remaining": preview.remaining,
            "message": preview.message,
            "can_apply": preview.can_apply and preview.message is None,
        }

    async def distribution_result(self, org_id: uuid.UUID, applied: Applied) -> Body:
        return {
            "distribution": encode("dst", applied.distribution),
            "applied": len(applied.views) + len(applied.steps),
            "units": await self.units(org_id, applied.views),
            "warnings": [warning.body() for warning in applied.warnings],
        }

    async def assignment_result(self, view: ItemView, warnings: Sequence[ChangeWarning]) -> Body:
        """``AssignmentResult``: the item after the change and the warnings that never refuse it (R59.5)."""
        return {"item": await self.item(view), "step": None, "warnings": [w.body() for w in warnings]}

    async def member_refs(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> list[Body | None]:
        book = await self._references.book(org_id, members=member_ids)
        return [book.member(member) for member in member_ids]

    async def item_page(self, org_id: uuid.UUID, page: Page[ItemView] | ItemPage) -> Body:
        body: Body = {"items": await self.items(org_id, page.items), "next_cursor": page.next_cursor}
        if isinstance(page, ItemPage) and page.total is not None:
            body["total"] = page.total
        return body

    @staticmethod
    def _item(view: ItemView, book: ReferenceBook) -> Body:
        item = view.item
        team = item.assignee_team_id
        assignee = None
        if item.assignee_member_id or team or item.assignee_agent_id:
            responsible = item.responsible
            assignee = {
                "kind": responsible.kind.value if responsible is not None else "person",
                "member": book.member(item.assignee_member_id),
                "team": {"id": encode("team", team), "name": view.team_names[team]}
                if team is not None and team in view.team_names
                else None,
                "agent": book.agent(item.assignee_agent_id),
            }
        lock = None
        if view.lock is not None:
            holder = book.member(view.lock.holder_member_id)
            if holder is not None:
                lock = {
                    "claim": encode("clm", view.lock.claim_id),
                    "holder": holder,
                    "linked_branch": view.lock.linked_branch,
                    "lease_end": {
                        "at": format_time(view.lock.lease_end),
                        "seconds_remaining": view.lock.seconds_remaining,
                    },
                    "last_renewed_at": _time(view.lock.last_renewed_at),
                    "renewed_by": item.lock_renewed_by,
                }
        body: Body = {
            "id": item.human_id,
            "uuid": encode("itm", item.id),
            "type": item.type.value,
            **({"template": item.template_ref, "fields": dict(item.fields)} if item.template_ref is not None else {}),
            "project": {"id": encode("prj", item.project_id), "key": view.project_key}
            if item.project_id is not None and view.project_key is not None
            else None,
            "initiative": {"id": encode("ini", item.initiative_id), "slug": view.initiative_slug}
            if item.initiative_id is not None and view.initiative_slug is not None
            else None,
            "title": item.title,
            "state": item.state.value,
            "bucket": item.bucket.value,
            "priority": item.priority.value,
            "assignee": assignee,
            "lock": lock,
            "due_date": item.due_date.isoformat() if item.due_date is not None else None,
            "description": {key: authored(text, book, TEXT_LIMIT) for key, text in item.description.items()},
            "criteria": [{"text": authored(c.text, book, 1_000), "checked": c.checked} for c in item.criteria],
            "estimate_minutes": item.estimate_minutes,
            "spent_minutes": view.spent_minutes,
            "parent": view.parent_human_id,
            "children_open": view.children_open,
            "blocked_by_open": list(view.blocked_by_open),
            "labels": list(view.label_names),
            "external_refs": list(item.external_refs),
            "links": [{"kind": link.kind.value, "ref": link.ref} for link in item.links],
            "watching": view.watching,
            "allowed_transitions": item.allowed_events(),
            "imported": item.imported,
            "closed_at": _time(item.closed_at),
            "closed_by": book.member(item.closed_by_member_id),
            "created_at": format_time(item.created_at),
            "updated_at": format_time(item.updated_at),
            "version": item.version,
            "plan": {"id": view.plan[0], "title": view.plan[1]} if view.plan is not None else None,
            "milestone": view.milestone,
            "accountable": book.member(item.accountable_member_id),
            "consulted": [assignee_ref(h, book, view.team_names) for h in _ordered(item.consulted)],
            "informed": [assignee_ref(h, book, view.team_names) for h in _ordered(item.informed)],
            "capability": item.capability,
            "rank": item.board_rank or "",
            "overdue": view.overdue,
            "take_requests_open": view.take_requests_open,
        }
        return {key: value for key, value in body.items() if value is not None or key in _NULLABLE_ITEM_FIELDS}

    # -- comments and the changelog ------------------------------------------------------------------------------

    async def comments(self, org_id: uuid.UUID, views: Sequence[CommentView]) -> list[Body]:
        mentioned = [m for view in views for m in view.comment.mentions]
        book = await self._references.book(
            org_id,
            attributions=[view.comment.attribution for view in views],
            members=mentioned + _authors(view.comment.text for view in views),
        )
        bodies: list[Body] = []
        for view in views:
            comment = view.comment
            bodies.append(
                {
                    "id": encode("cmt", comment.id),
                    "item": view.item_human_id,
                    "text": authored(comment.text, book, COMMENT_LIMIT)
                    if not comment.deleted
                    else {"text": "", "author": book.member(comment.author_member_id), "framed": ""},
                    "attribution": book.attribution(comment.attribution, comment.created_at),
                    "mentions": [{"member": book.member(member), "team": None} for member in comment.mentions],
                    "created_at": format_time(comment.created_at),
                    "edited_at": _time(comment.edited_at),
                    "deleted": comment.deleted,
                    "version": comment.version,
                }
            )
        return bodies

    async def comment(self, view: CommentView) -> Body:
        return (await self.comments(view.comment.org_id, [view]))[0]

    async def comment_page(self, org_id: uuid.UUID, page: Page[CommentView]) -> Body:
        return {"items": await self.comments(org_id, page.items), "next_cursor": page.next_cursor}

    async def changelog_page(self, org_id: uuid.UUID, page: Page[ChangelogLine]) -> Body:
        """``ChangelogEntryPage``: each entry's payload as ``ChangelogChange``, an assignment's responsible before
        and after resolved now as the reader may see them, the person first (ADR 0048)."""
        holders = [h for line in page.items for h in (line.assignee_from, line.assignee_to) if h is not None]
        book = await self._references.book(
            org_id,
            attributions=[line.attribution for line in page.items],
            members=[
                *(line.reason_author for line in page.items if line.reason_author is not None),
                *(line.original_member for line in page.items if line.original_member is not None),
                *(holder.member_id for holder in holders if holder.member_id is not None),
            ],
            agents=[holder.agent_id for holder in holders if holder.agent_id is not None],
        )
        items: list[Body] = []
        for line in page.items:
            reason = None
            if line.reason is not None:
                reason = authored(TextField("reason", line.reason, line.reason_author), book, REASON_LIMIT)
            items.append(
                {
                    "version": line.version,
                    "at": format_time(line.at),
                    "attribution": book.attribution(line.attribution, line.at),
                    "type": line.type,
                    "change": _changelog_change(line, book),
                    "reason": reason,
                    "original_time": line.original_time,
                    "original_actor": _original_actor(book, line.original_member),
                    "entry": encode("jre", line.entry_id),
                }
            )
        return {"items": items, "next_cursor": page.next_cursor}

    @staticmethod
    def dependencies(found: Dependencies) -> Body:
        return {
            "blocked_by": [dependency_body(row) for row in found.blocked_by],
            "blocks": [dependency_body(row) for row in found.blocks],
        }

    # -- plans ---------------------------------------------------------------------------------------------------

    async def plans(self, org_id: uuid.UUID, views: Sequence[PlanView], *, with_body: bool) -> list[Body]:
        members = [v.plan.approved_by_member_id for v in views if v.plan.approved_by_member_id is not None]
        members += _authors(v.plan.body for v in views)
        members += [
            m for v in views for m in (v.plan.owner_member_id, v.plan.default_accountable_member_id) if m is not None
        ]
        book = await self._references.book(org_id, members=members)
        return [self._plan(view, book, with_body=with_body) for view in views]

    async def plan(self, view: PlanView) -> Body:
        return (await self.plans(view.plan.org_id, [view], with_body=True))[0]

    async def plan_page(self, org_id: uuid.UUID, page: Page[PlanView]) -> Body:
        return {"items": await self.plans(org_id, page.items, with_body=False), "next_cursor": page.next_cursor}

    @staticmethod
    def _plan(view: PlanView, book: ReferenceBook, *, with_body: bool) -> Body:
        plan = view.plan
        return {
            "id": plan.human_id,
            "uuid": encode("pln", plan.id),
            "kind": plan.kind.value,
            "project": _id("prj", plan.project_id),
            "initiative": _id("ini", plan.initiative_id),
            "title": plan.title,
            "state": plan.state.value if plan.state is not None else None,
            "version": view.body_version or plan.version,
            "sha256": plan.sha256,
            "approved_version": plan.approved_version,
            "approved_by": book.member(plan.approved_by_member_id),
            "superseded_by": view.superseded_by_human_id,
            "path_hint": plan.path_hint,
            "body": authored(plan.body, book, PLAN_LIMIT) if with_body else None,
            "anchors": [
                anchor_body(plan, a) for a in sorted(plan.anchors.values(), key=lambda a: (a.first_version, a.anchor))
            ],
            "imported": plan.imported,
            "created_at": format_time(plan.created_at),
            "updated_at": format_time(plan.updated_at),
            "owner": book.member(plan.owner_member_id),
            "owner_active": view.owner_active,
            "settings": {
                "open_to_take": plan.open_to_take,
                "default_accountable": book.member(plan.default_accountable_member_id),
                "milestone": view.milestone,
                "version": plan.settings_version,
            }
            if plan.holds_work
            else None,
        }

    async def revision_page(self, org_id: uuid.UUID, page: Page[RevisionView]) -> Body:
        revisions = [view.revision for view in page.items]
        attributions = [r.attribution for r in revisions if r.attribution is not None]
        book = await self._references.book(
            org_id, attributions=attributions, members=_authors(r.reason for r in revisions)
        )
        items: list[Body] = []
        for revision in revisions:
            attribution = _made_by(revision.attribution)
            reason = revision.reason or TextField("reason", "", revision.member_id)
            items.append(
                {
                    "version": revision.version,
                    "sha256": revision.sha256,
                    "body_changed": revision.body_changed,
                    "approval_reset_from": revision.approval_covered_version,
                    "reason": authored(reason, book, REASON_LIMIT),
                    "attribution": book.attribution(attribution, revision.created_at),
                    "created_at": format_time(revision.created_at),
                }
            )
        return {"items": items, "next_cursor": page.next_cursor}

    # -- search --------------------------------------------------------------------------------------------------

    async def search_page(self, org_id: uuid.UUID, page: Page[SearchHit]) -> Body:
        item_ids = [hit.record_id for hit in page.items if hit.kind is DocumentKind.ITEM]
        items = await self._items.many(org_id, item_ids) if item_ids else {}
        hits: list[Body] = []
        for hit in page.items:
            if hit.kind is DocumentKind.ITEM:
                found = items.get(hit.record_id)
                ref = found.human_id if found is not None else encode("itm", hit.record_id)
            elif hit.kind is DocumentKind.COMMENT and hit.item is not None:
                # A comment's ref names its item, then the comment, as InboxItem.ref does (SearchHit.ref).
                ref = f"{hit.item}#{encode('cmt', hit.record_id)}"
            else:
                ref = encode(_HIT_PREFIX.get(hit.kind, "itm"), hit.record_id)
            hits.append(
                {
                    "kind": hit.kind.value,
                    "ref": ref,
                    "title": hit.title,
                    "snippet": hit.snippet[:200],
                    "project": _id("prj", hit.project_id),
                    "rank": hit.rank,
                }
            )
        return {"items": hits, "next_cursor": page.next_cursor}


# Fields of WorkItem the contract allows as null; the others are left out when there is nothing to say.
_NULLABLE_ITEM_FIELDS = frozenset(
    {
        "assignee",
        "lock",
        "due_date",
        "estimate_minutes",
        "spent_minutes",
        "parent",
        "closed_at",
        "closed_by",
        "plan",
        "milestone",
        "accountable",
        "capability",
    }
)


def _made_by(attribution: Attribution | None) -> Attribution:
    if attribution is None:
        raise ValueError("a stored plan revision names who made it")
    return attribution


GOAL_LIMIT = 2_000
"""A run's goal, as a run takes it (``createRun``)."""


def _assigned_step_unit(assigned: AssignedStep, book: ReferenceBook) -> Body:
    """A step of My work as a ``WorkUnit``: its run's item (title and due date, R57.15, D473) when the reader may see
    it, its run's goal framed as authored text, and the first open step it waits for (D516)."""
    step = assigned.step
    facts = StepFacts(assigned.item, step.goal, step.waits_for)
    return _step_unit(step, assigned.plan, book, assigned.team_names, assigned.take_requests_open, facts)


def _step_unit(
    step: RunStep,
    plan: str | None,
    book: ReferenceBook,
    teams: Mapping[uuid.UUID, str],
    takes: int,
    facts: StepFacts | None,
) -> Body:
    """A run step as a ``WorkUnit``: the step's name and state, its roles, its kind of work as its capability, and
    what ``facts`` names: its run's item, the run's goal framed as authored text, and the step it waits for (D580);
    a producer that read none sends them null."""
    responsible = None
    if step.responsible is not None:
        responsible = assignee_ref(step.responsible, book, teams)
        if step.responsible.lane_id is not None:
            responsible["lane"] = {"id": encode("lan", step.responsible.lane_id), "label": ""}
    facts = facts or StepFacts()
    return step_work_unit(
        step_id=step.step_id,
        number=step.number,
        name=step.name,
        run_id=step.run_id,
        project_id=step.project_id,
        plan=plan,
        state=step.state,
        roles=UnitRoles(
            responsible=responsible,
            accountable=book.member(step.accountable),
            consulted=[assignee_ref(h, book, teams) for h in _ordered(step.consulted)],
            informed=[assignee_ref(h, book, teams) for h in _ordered(step.informed)],
        ),
        capability=step.kind_of_work,
        estimate_minutes=step.estimate_minutes,
        take_requests_open=takes,
        version=step.version,
        item=facts.item,
        run_goal=authored(facts.goal, book, GOAL_LIMIT) if facts.goal is not None else None,
        waits_for=facts.waits_for,
    )


def plan_work_markdown(body: Body) -> str:
    """Who does what as Markdown for a handoff note (R31.5): one line per unit, the person first on an agent."""
    plan = body["plan"]
    lines = [f"# Who does what: {plan['id']} {sanitize_inline(plan['title'], 200)}", ""]
    for unit in body["units"]:
        who = "unassigned"
        responsible = unit.get("responsible")
        if responsible is not None:
            member = responsible.get("member") or {}
            team = responsible.get("team") or {}
            agent = responsible.get("agent") or {}
            who = member.get("display_name") or team.get("name") or agent.get("host_kind") or "unassigned"
            if responsible.get("kind") == "agent":
                who = f"{who}'s {agent.get('host_kind', 'agent')}"
        title = sanitize_inline(unit["title"], 200)
        lines.append(f"- {unit['id']} {title} — {unit['state'].replace('_', ' ')} — {sanitize_inline(who, 100)}")
    totals = body["totals"]
    lines += ["", f"Unassigned {totals['unassigned']} · overdue {totals['overdue']} · blocked {totals['blocked']}"]
    return "\n".join(lines) + "\n"


def _lane_holder(kind: str, holder_id: uuid.UUID, book: ReferenceBook) -> Holder:
    if kind == "agt":
        agent = book.agent(holder_id) or {}
        member = agent.get("member") or {}
        person = member.get("id")
        return Holder.agent(holder_id, person=decode(person, "mbr") if isinstance(person, str) else None)
    if kind == "team":
        return Holder.team(holder_id)
    return Holder.person(holder_id)


def _scope_id(scope: BoardScope) -> str:
    prefix = {"project": "prj", "initiative": "ini", "team": "team", "mine": "mbr"}.get(scope.kind)
    if prefix is None:
        return scope.wire_id or encode("pln", scope.id)
    return encode(prefix, scope.id)


def _card(
    view: ItemView,
    book: ReferenceBook,
    moves: Sequence[ItemEvent],
    steps: tuple[int, int] | None = None,
    marks: Sequence[Mapping[str, Any]] = (),
) -> Body:
    """``BoardCard``: a projection of the item, the person first on an agent, its run's steps done of counted and
    its results' marks, and the moves the reader may make."""
    item = view.item
    responsible = item.responsible
    lock_holder = view.lock.holder_member_id if view.lock is not None else None
    milestone_due = view.milestone.get("due_date") if view.milestone else None
    return {
        "id": item.human_id,
        "title": item.title,
        "type": item.type.value,
        "source": None,
        "state": item.state.value,
        "responsible": assignee_ref(responsible, book, view.team_names) if responsible is not None else None,
        "lock_holder": book.member(lock_holder)
        if lock_holder is not None and lock_holder != item.assignee_member_id
        else None,
        "priority": item.priority.value,
        "due_date": item.due_date.isoformat() if item.due_date is not None else None,
        "overdue": view.overdue,
        "due_after_milestone": bool(item.due_date and milestone_due and item.due_date.isoformat() > str(milestone_due)),
        "blocked_by": list(view.blocked_by_open),
        "milestone": view.milestone,
        "plan": {"id": view.plan[0], "title": view.plan[1]} if view.plan is not None else None,
        "labels": list(view.label_names[:3]),
        "more_labels": max(0, len(view.label_names) - 3),
        "steps": {"done": steps[0], "counted": steps[1]} if steps is not None else None,
        "marks": [dict(mark) for mark in marks],
        "take_requested": view.take_requested,
        "take_requested_by": book.member(view.take_requested_by) if view.take_requested_by is not None else None,
        "rank": item.board_rank or "",
        "version": item.version,
        "moves": [
            {"event": event.value, "to": WorkItem.target_of(event).value, "needs_reason": WorkItem.needs_reason(event)}
            for event in moves
        ],
    }


def board_limits_body(kind: BoardScopeKind, scope_id: uuid.UUID, limits: Sequence[WipLimit], version: int) -> Body:
    return {
        "scope": {"kind": kind.value, "id": scope_id_of(kind, scope_id)},
        "columns": [
            {"state": limit.state.value, "limit": limit.limit, "lane_limit": limit.lane_limit} for limit in limits
        ],
        "version": max(version, 1),
    }


def scope_id_of(kind: BoardScopeKind, scope_id: uuid.UUID) -> str:
    return encode({"project": "prj", "plan": "pln", "team": "team"}[kind.value], scope_id)


def board_markdown(body: Body) -> str:
    """A board as Markdown for a handoff note (R31.5): each column with its count and its cards."""
    lines = [f"# Board: {body['scope']['label']}", ""]
    for column in body["columns"]:
        limit = f" of {column['limit']}" if column["limit"] is not None else ""
        lines.append(f"## {column['label']} ({column['count']}{limit})")
        for lane in body["lanes"]:
            for cell in lane["cells"]:
                if cell["state"] != column["state"]:
                    continue
                for card in cell["cards"]:
                    lines.append(f"- {card['id']} {sanitize_inline(card['title'], 200)}")
        lines.append("")
    return "\n".join(lines)
