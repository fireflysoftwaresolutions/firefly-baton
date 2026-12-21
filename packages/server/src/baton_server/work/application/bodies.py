"""The work context's records as the contract writes them (``WorkItem``, ``Comment``, ``Label``, ``Dependency``,
``ChangelogEntry``, ``Plan``, ``PlanRevision``, ``PlanAnchor``, ``SearchHit``, the reconcile and merge reports),
shared by REST and MCP.

Each answer reads the references it names in one batch (``References.book``); a lock's lease answers its seconds
remaining from database time; free text comes as ``AuthoredText`` with the frame agents receive.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame
from baton_server.work.application.plans import BodyCheck
from baton_server.work.application.ports import DependencyRow, SearchHit, WorkItemRepository
from baton_server.work.application.views import (
    ChangelogLine,
    CommentView,
    Dependencies,
    ItemPage,
    ItemView,
    MergeResult,
    PlanView,
    ReconcileReport,
    RevisionView,
)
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
    def __init__(self, references: References, clock: DatabaseClock, items: WorkItemRepository) -> None:
        self._references = references
        self._clock = clock
        self._items = items

    # -- items ---------------------------------------------------------------------------------------------------

    async def items(self, org_id: uuid.UUID, views: Sequence[ItemView]) -> list[Body]:
        members: list[uuid.UUID] = []
        agents: list[uuid.UUID] = []
        for view in views:
            item = view.item
            members += [m for m in (item.assignee_member_id, item.closed_by_member_id) if m is not None]
            members += [view.lock.holder_member_id] if view.lock is not None else []
            members += _authors([*item.description.values(), *(c.text for c in item.criteria)])
            agents += [item.assignee_agent_id] if item.assignee_agent_id is not None else []
        book = await self._references.book(org_id, members=members, agents=agents)
        now = await self._clock.now() if any(view.lock is not None for view in views) else None
        return [self._item(view, book, now) for view in views]

    async def item(self, view: ItemView) -> Body:
        return (await self.items(view.item.org_id, [view]))[0]

    async def item_page(self, org_id: uuid.UUID, page: Page[ItemView] | ItemPage) -> Body:
        body: Body = {"items": await self.items(org_id, page.items), "next_cursor": page.next_cursor}
        if isinstance(page, ItemPage) and page.total is not None:
            body["total"] = page.total
        return body

    @staticmethod
    def _item(view: ItemView, book: ReferenceBook, now: dt.datetime | None) -> Body:
        item = view.item
        team = item.assignee_team_id
        assignee = None
        if item.assignee_member_id or team or item.assignee_agent_id:
            assignee = {
                "member": book.member(item.assignee_member_id),
                "team": {"id": encode("team", team), "name": view.team_names[team]}
                if team is not None and team in view.team_names
                else None,
                "agent": book.agent(item.assignee_agent_id),
            }
        lock = None
        if view.lock is not None and now is not None:
            holder = book.member(view.lock.holder_member_id)
            if holder is not None:
                remaining = max(0, int((view.lock.lease_end - now).total_seconds()))
                lock = {
                    "claim": encode("clm", view.lock.claim_id),
                    "holder": holder,
                    "linked_branch": view.lock.linked_branch,
                    "lease_end": {"at": format_time(view.lock.lease_end), "seconds_remaining": remaining},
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
        book = await self._references.book(
            org_id,
            attributions=[line.attribution for line in page.items],
            members=[
                *(line.reason_author for line in page.items if line.reason_author is not None),
                *(line.original_member for line in page.items if line.original_member is not None),
            ],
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
                    "change": dict(line.change),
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
    {"assignee", "lock", "due_date", "estimate_minutes", "spent_minutes", "parent", "closed_at", "closed_by"}
)


def _made_by(attribution: Attribution | None) -> Attribution:
    if attribution is None:
        raise ValueError("a stored plan revision names who made it")
    return attribution
