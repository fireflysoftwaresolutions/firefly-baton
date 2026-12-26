"""Reading another member's history (D51, ADR 0025 decision 2, R16.11, D81).

A history query that names another member (a ``member`` or ``device`` filter of ``listSessions``, a ``member``,
``agent``, ``device`` or ``session`` filter of ``listJournalEntries``, ``getSession`` of an older session, or an
``as_of`` read of them) needs the ``admin`` or ``auditor`` role and an ``X-Baton-Access-Reason`` of 10 to 500
characters. baton appends ``access.member_history_read`` with the reason before it answers. The header is
percent-encoded for non-ASCII text (RFC 3986), so it is decoded first and counted in characters.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import unquote

from pyfly.domain import ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.principal import OrgRole

REASON_MIN = 10
REASON_MAX = 500
HEADER_MAX = 3 * 4 * REASON_MAX  # every character percent-encoded as four UTF-8 bytes


class HistoryOperation(StrEnum):
    LIST_SESSIONS = "listSessions"
    LIST_JOURNAL_ENTRIES = "listJournalEntries"
    GET_SESSION = "getSession"
    GET_HANDOFF = "getHandoff"


READER_ROLES = frozenset({OrgRole.ADMIN, OrgRole.AUDITOR})


@dataclass(frozen=True, slots=True)
class HistoryRead(ValueObject):
    """One permitted read of another member's history, ready for the journal."""

    subject_member_id: uuid.UUID
    operation: HistoryOperation
    filters: tuple[str, ...]
    reader_role: OrgRole
    reason: str
    reader_member_id: uuid.UUID | None

    def entry(self) -> EntryDraft:
        return EntryDraft(
            "access.member_history_read",
            "member",
            self.subject_member_id,
            {"operation": self.operation.value, "filters": list(self.filters), "reader_role": self.reader_role.value},
            (TextField("reason", self.reason, self.reader_member_id),),
        )


def decode_reason(header: str | None) -> str | None:
    """The reason as the person typed it, or None when the header is absent or blank."""
    if header is None:
        return None
    if len(header) > HEADER_MAX or not header.isascii():
        raise ValidationFailed(
            "X-Baton-Access-Reason is 10 to 500 characters, percent-encoded.",
            errors=[("/X-Baton-Access-Reason", "not percent-encoded text")],
            slug=ProblemType.REASON_REQUIRED,
        )
    text = " ".join(unquote(header, errors="strict").split())
    return text or None


def permit_history_read(
    *,
    reader_role: OrgRole | None,
    reader_member_id: uuid.UUID | None,
    subject_member_id: uuid.UUID,
    operation: HistoryOperation,
    filters: Sequence[str],
    reason_header: str | None,
) -> HistoryRead:
    """The role first (403 ``forbidden``), then the reason (422 ``reason-required``)."""
    if reader_role is None or reader_role not in READER_ROLES:
        raise Forbidden("Another member's history is open to admins and auditors only.")
    try:
        reason = decode_reason(reason_header)
    except UnicodeDecodeError:
        reason = None
    if reason is None or not REASON_MIN <= len(reason) <= REASON_MAX:
        raise ValidationFailed(
            "Say why you read this member's history (10 to 500 characters in X-Baton-Access-Reason).",
            errors=[("/X-Baton-Access-Reason", "missing or out of range")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return HistoryRead(
        subject_member_id=subject_member_id,
        operation=operation,
        filters=tuple(sorted(set(filters))),
        reader_role=reader_role,
        reason=reason,
        reader_member_id=reader_member_id,
    )
