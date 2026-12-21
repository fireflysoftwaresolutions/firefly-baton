"""Search documents (R25.7, D32, ADR 0021): what each record contributes to the one search table.

The context that owns a record writes its document in the record's transaction; the database turns title and body
into the weighted ``tsvector``. A deleted comment has no document.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pyfly.domain import ValueObject

from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import WorkItem
from baton_server.work.domain.plans import Plan

BODY_LIMIT: Final = 100_000


class DocumentKind(StrEnum):
    ITEM = "item"
    NOTE_SECTION = "note_section"
    PLAN = "plan"
    LESSON = "lesson"
    COMMENT = "comment"
    INITIATIVE = "initiative"


@dataclass(frozen=True, slots=True)
class SearchDocument(ValueObject):
    kind: DocumentKind
    record_id: uuid.UUID
    title: str
    body: str
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    author_member_id: uuid.UUID | None = None


def _join(*parts: str) -> str:
    return "\n".join(part for part in parts if part)[:BODY_LIMIT]


def item_document(item: WorkItem) -> SearchDocument:
    body = _join(*(text.text for text in item.description.values()), *(c.text.text for c in item.criteria))
    return SearchDocument(
        DocumentKind.ITEM,
        item.id,
        f"{item.human_id} {item.title}",
        body,
        item.project_id,
        item.initiative_id,
        item.created_by_member_id,
    )


def comment_document(comment: Comment, project_id: uuid.UUID | None, item_human_id: str) -> SearchDocument | None:
    if comment.deleted:
        return None
    return SearchDocument(
        DocumentKind.COMMENT,
        comment.id,
        f"Comment on {item_human_id}",
        comment.text.text[:BODY_LIMIT],
        project_id,
        None,
        comment.author_member_id,
    )


def plan_document(plan: Plan) -> SearchDocument:
    return SearchDocument(
        DocumentKind.PLAN,
        plan.id,
        f"{plan.human_id} {plan.title}",
        plan.body.text[:BODY_LIMIT],
        plan.project_id,
        plan.initiative_id,
        plan.last_revised_by_member_id,
    )
