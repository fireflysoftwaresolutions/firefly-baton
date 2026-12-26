"""State verification's comparison (R50.8, ADR 0035 decision 8; contracts/events.md "The verified state").

Each verified family's subjects carry ``after`` on their journal entries: the verified fields of the subject after
the change. The fold keeps, for each subject, the ``after`` of its latest entry at or before a position; the state
reader reads the subject's row as of that position and projects it onto the same fields. :func:`difference` compares
the two for one subject in canonical values (UUIDs as strings, times in the journal's fixed form), field by field in
RFC 8785 key order, and answers the first difference, a subject missing on one side, or None when they agree.

Ended claims leave the state tables 30 days after they ended, in batches the journal records as
``retention.state_removed`` with their cutoff (ADR 0036); a terminal claim whose last entry is older than a
cleanup's cutoff may be gone from the state, and is then not a difference.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, cast

from baton_protocol.canonical import canonical_json
from baton_server.journal.domain.entries import canonical_value


class Family(StrEnum):
    CLAIMS = "claims"
    WORK_ITEMS = "work_items"
    HANDOFFS = "handoffs"
    RUNS = "runs"


SUBJECT_TYPES: Final[Mapping[Family, tuple[str, ...]]] = {
    Family.CLAIMS: ("claim",),
    Family.WORK_ITEMS: ("item",),
    Family.HANDOFFS: ("handoff",),
    Family.RUNS: ("run", "step"),
}
"""The journal subject types of each family, in the order a verification walks them."""

VERIFIED_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "claim": (
        "state",
        "mode",
        "lease_class",
        "holder_session",
        "holder_member",
        "fencing_token",
        "resource_key",
        "carried_by",
        "parked_from_handoff",
        "ended_reason",
        "successor",
        "version",
    ),
    "item": (
        "state",
        "type",
        "template",
        "bucket",
        "priority",
        "assignee_member",
        "assignee_team",
        "assignee_agent",
        "parent",
        "lock_claim",
        "version",
    ),
    "handoff": (
        "state",
        "sender_session",
        "receiver_member",
        "receiver_team",
        "accepting_session",
        "claims",
        "items",
        "claims_parked_until",
        "version",
    ),
    "run": ("state", "owner", "session", "playbook", "item", "version"),
    "step": (
        "run",
        "number",
        "state",
        "outcome",
        "assignee_member",
        "assignee_agent",
        "definition_key",
        "instance",
        "version",
    ),
}
"""The ``after`` fields of each subject type (events.md "The verified state")."""

LIVE_CLAIM_STATES: Final = frozenset({"granted", "waiting"})
"""Claims in these states are never removed by the cleanup of ended claims."""

NO_PROJECT: Final = uuid.UUID(int=0)
"""A walk narrowed to the subjects of no project, in place of a project's id: a run started outside a project, a claim
of no project. Their entries are on the organization's chain; no project's id is the nil UUID."""


@dataclass(frozen=True, slots=True)
class Folded:
    """A subject's latest ``after`` at or before the verified position, with that entry's position and time: the
    subject's verified fields, or, in an entry written before D498, a JSON value that is no state."""

    subject: str
    after: object
    position: int
    recorded_at: dt.datetime


@dataclass(frozen=True, slots=True)
class Stated:
    """A subject's state row as of the verified position, projected onto its verified fields."""

    subject: str
    fields: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Difference:
    """The first disagreement: a field that differs (``field`` set), or a subject missing on one side
    (``missing_in``); ``journal_position`` is the position of the subject's latest entry, 0 when it has none."""

    family: Family
    subject_type: str
    subject: str
    field: str | None
    journal_value: Any
    state_value: Any
    missing_in: str | None
    journal_position: int


def projected(subject_type: str, values: Mapping[str, Any]) -> dict[str, Any]:
    """``values`` on the subject type's verified fields, in canonical values and RFC 8785 key order; a field the
    values leave out is null."""
    return {name: canonical_value(values.get(name)) for name in sorted(VERIFIED_FIELDS[subject_type])}


def verified_fields(after: object) -> Mapping[str, Any] | None:
    """``after`` as the verified fields it holds, or None when it is no object (an entry written before D498)."""
    return cast("Mapping[str, Any]", after) if isinstance(after, Mapping) else None


def removed_by_cleanup(subject_type: str, folded: Folded, removed_before: dt.datetime | None) -> bool:
    """Whether the cleanup of ended claims may have removed the subject: a terminal claim whose latest entry (its
    end, written in the transaction that set ``ended_at``) is older than the latest cleanup's cutoff."""
    return (
        subject_type == "claim"
        and removed_before is not None
        and (fields := verified_fields(folded.after)) is not None
        and fields.get("state") not in LIVE_CLAIM_STATES
        and folded.recorded_at < removed_before
    )


def difference(
    family: Family,
    subject_type: str,
    folded: Folded | None,
    stated: Stated | None,
    *,
    removed_before: dt.datetime | None = None,
) -> Difference | None:
    """The first difference between one subject's fold and its state, or None when they agree (or when the claims
    cleanup removed it). An ``after`` that is no object is no state: the journal holds none for the subject, so the
    subject is missing in the journal, with that ``after`` as the journal's value."""
    if folded is None and stated is None:
        raise ValueError("a comparison names the subject on at least one side")
    after = None if folded is None else verified_fields(folded.after)
    if folded is not None and after is None:
        state = None if stated is None else projected(subject_type, stated.fields)
        return Difference(family, subject_type, folded.subject, None, folded.after, state, "journal", folded.position)
    if stated is None and folded is not None:
        if removed_by_cleanup(subject_type, folded, removed_before):
            return None
        return Difference(
            family,
            subject_type,
            folded.subject,
            None,
            projected(subject_type, after or {}),
            None,
            "state",
            folded.position,
        )
    if folded is None and stated is not None:
        return Difference(
            family, subject_type, stated.subject, None, None, projected(subject_type, stated.fields), "journal", 0
        )
    assert folded is not None  # noqa: S101 - both sides are named past the checks above
    assert stated is not None  # noqa: S101
    if folded.subject != stated.subject:
        raise ValueError("a comparison is of one subject")
    journal = projected(subject_type, after or {})
    state = projected(subject_type, stated.fields)
    for name in journal:
        if canonical_json(journal[name]) != canonical_json(state[name]):  # JCS-equal: true is not 1
            return Difference(
                family, subject_type, folded.subject, name, journal[name], state[name], None, folded.position
            )
    return None
