"""Comments on work items (R25.4): up to 10,000 characters, mentions resolved when written, edited by their author.

Deleting a comment erases its text; the journal keeps the fact that it existed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.domain import AggregateRoot

from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

COMMENT_LIMIT: Final = 10_000


def _check_length(text: TextField) -> None:
    if not 1 <= len(text.text) <= COMMENT_LIMIT:
        raise ValidationFailed("A comment is 1 to 10,000 characters.", errors=[("/text", "length")])


@dataclass(slots=True, eq=False)
class Comment(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    item_id: uuid.UUID
    attribution: Attribution
    """Who wrote it, whole (data-model.md, "Attribution columns"); always a member or that member's agent."""
    text: TextField
    created_at: dt.datetime
    edited_at: dt.datetime | None = None
    deleted_at: dt.datetime | None = None
    mentions: tuple[uuid.UUID, ...] = ()
    version: int = 1

    @classmethod
    def write(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        item_id: uuid.UUID,
        attribution: Attribution,
        text: TextField,
        mentions: Sequence[uuid.UUID],
        now: dt.datetime,
    ) -> tuple[Comment, list[DomainEvent]]:
        if attribution.member_id is None:
            raise Forbidden("A member, or an agent on its member's behalf, writes a comment.")
        _check_length(text)
        comment = cls(id, org_id, item_id, attribution, text, now, mentions=tuple(mentions))
        return comment, [comment._event("comment.added", (text,))]

    @property
    def author_member_id(self) -> uuid.UUID:
        member = self.attribution.member_id
        if member is None:
            raise ValueError("a comment is written by a member")
        return member

    @property
    def agent_id(self) -> uuid.UUID | None:
        return self.attribution.agent_id

    @property
    def session_id(self) -> uuid.UUID | None:
        return self.attribution.session_id

    @property
    def deleted(self) -> bool:
        return self.deleted_at is not None

    def edit(
        self,
        text: TextField,
        *,
        editor_member_id: uuid.UUID | None,
        mentions: Sequence[uuid.UUID],
        based_on: int | None,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        if self.deleted:
            raise TransitionNotAllowed("comment", "deleted", "edit", [])
        if editor_member_id != self.author_member_id:
            raise Forbidden("Only the author edits a comment.")
        next_version = require_version(self.version, based_on)
        _check_length(text)
        self.text = text
        self.mentions = tuple(mentions)
        self.edited_at = now
        self.version = next_version
        return [self._event("comment.edited", (text,))]

    def delete(self, *, by_member_id: uuid.UUID | None, maintainer: bool, now: dt.datetime) -> list[DomainEvent]:
        if self.deleted:
            raise TransitionNotAllowed("comment", "deleted", "delete", [])
        if by_member_id != self.author_member_id and not maintainer:
            raise Forbidden("The author or a maintainer deletes a comment.")
        self.deleted_at = now
        self.version += 1
        return [self._event("comment.deleted", ())]

    def _event(self, event_type: str, texts: tuple[TextField, ...]) -> DomainEvent:
        payload = {"item": str(self.item_id), "mentions": [str(target) for target in self.mentions]}
        return DomainEvent(event_type, "comment", self.id, payload, texts)
