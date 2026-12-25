"""Person confirmations (ADR 0047, D169): what one is, when it may be used, and what the person reads of it.

A device token's write that a token an agent holds could not make waits for its person: baton records a pending
confirmation of that exact request (member, device, operation, method, path, the sorted query string's digest and
the RFC 8785 body digest), valid five minutes by the database's clock, at most five pending per member. The person
approves or declines it in the console; the retried request uses an approved one once.

The summary the person reads is baton's own words: a fixed phrase per operation, the target its path and query name,
and every field the body sets. Values the requester chose as free text are never shown, only how long they are;
member ids read as the member's name; a body key that is not a contract field name, or a query key that is not
one of the operation's declared query parameters, makes the request not confirmable, so no text the requester
chose reaches the summary. A request whose every change does not fit in the
summary is not confirmable.
"""

from __future__ import annotations

import datetime as dt
import hmac
import re
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, cast

from baton_server.shared.kernel.text import sanitize_inline

LIFETIME: Final = dt.timedelta(minutes=5)
PENDING_LIMIT: Final = 5
"""Pending and unexpired confirmations a member may have at once (else 429 rate-limited)."""
POLL_INTERVAL_SECONDS: Final = 2
SUMMARY_LIMIT: Final = 500

# What each confirmable operation does, in baton's words; the target ids of its path follow.
PHRASES: Final[Mapping[str, str]] = {
    "setMemberWork": "Set the capacity and capabilities of",
    "addAwayPeriod": "Add an away period for",
    "removeAwayPeriod": "Remove an away period of",
    "updateAgent": "Change agent",
    "createDelegation": "Let a service account act as you",
    "revokeDelegation": "Revoke delegation",
    "revokeToken": "Revoke token",
    "revokeDevice": "Revoke device",
    "createProject": "Create a project",
    "updateProject": "Change project",
    "archiveProject": "Archive project",
    "unarchiveProject": "Unarchive project",
    "createMilestone": "Add a milestone to project",
    "putProjectGrant": "Set the project grant, in project",
    "revokeProjectGrant": "Revoke the project grant, in project",
    "deleteProjectGrant": "Remove the project grant, in project",
    "updateMilestone": "Change milestone",
    "transitionMilestone": "Move milestone",
    "updateItem": "Change item",
    "delegateItem": "Delegate item",
    "assignItem": "Change who does item",
    "takeItem": "Take item",
    "moveItem": "Move the card of item",
    "putBoardLimits": "Set the WIP limits of the board",
    "addPlanWork": "Add work to plan",
    "removePlanWork": "Remove work from plan",
    "updatePlanSettings": "Change the settings of plan",
    "applyDistribution": "Apply a distribution to plan",
    "approvePlan": "Approve plan",
    "addSteps": "Add steps to run",
    "updateStep": "Change, in run",
    "assignStep": "Change who does, in run",
    "takeStep": "Take, in run",
    "reassignStep": "Reassign, in run",
    "approveStep": "Approve, in run",
    "approveResult": "Approve result",
    "rejectResult": "Reject result",
    "answerRequest": "Answer request",
    "declineRequest": "Decline request",
    "takeInboxItem": "Take inbox item",
}

# The query parameters each confirmable operation declares in contracts/openapi.yaml; an operation not listed
# declares none. The web framework ignores a query key it does not know, so without this list a key the requester
# chose would reach the summary as it is.
QUERY_PARAMETERS: Final[Mapping[str, frozenset[str]]] = {
    "putBoardLimits": frozenset({"project", "plan_board", "team"}),
}

# Every pattern is used with fullmatch: a "$" anchor would also match before a final line break ("Harmless\n").
_TYPEID: Final = re.compile(r"[a-z]{2,8}_[0-7][0-9a-hjkmnp-tv-z]{25}")
_HUMAN_ID: Final = re.compile(r"[A-Z]{1,3}-[0-9a-z]{11,13}")
# A short value baton can show as it is: an enum value, a date, a slug, an id. Anything else is free text.
_TOKEN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,63}")
# A body key baton names as it is: a contract field name. Any other key is the requester's choice, which never
# reaches the person's summary, so a body with one is not confirmable.
_KEY: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
_MAX_DEPTH: Final = 4


class ConfirmationState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DECLINED = "declined"
    USED = "used"


@dataclass(frozen=True, slots=True)
class Binding:
    """The request a confirmation is for."""

    member_id: uuid.UUID
    device_id: uuid.UUID
    operation: str
    method: str
    path: str
    query_sha256: bytes
    body_sha256: bytes


@dataclass(frozen=True, slots=True)
class PersonConfirmation:
    org_id: uuid.UUID
    id: uuid.UUID
    member_id: uuid.UUID
    device_id: uuid.UUID
    operation: str
    method: str
    path: str
    query_sha256: bytes
    """SHA-256 of the request's query string, its parameters sorted by name then value (of the empty string when
    there is none): a write whose target is in its query is confirmed for that target only."""
    body_sha256: bytes
    summary_text_id: uuid.UUID
    expires_at: dt.datetime
    state: ConfirmationState = ConfirmationState.PENDING
    created_at: dt.datetime | None = None
    decided_at: dt.datetime | None = None
    used_at: dt.datetime | None = None

    def expired(self, now: dt.datetime) -> bool:
        """Expired once ``expires_at`` passed, unless it was used or declined first."""
        return self.state in (ConfirmationState.PENDING, ConfirmationState.APPROVED) and self.expires_at <= now

    def shown_state(self, now: dt.datetime) -> str:
        """The state the contract shows: ``expired`` for a pending or approved one past its end."""
        return "expired" if self.expired(now) else self.state.value

    def binds(self, binding: Binding) -> bool:
        """Whether this confirmation is for exactly ``binding``: every field, the digests compared in constant time."""
        return (
            self.member_id == binding.member_id
            and self.device_id == binding.device_id
            and self.operation == binding.operation
            and self.method == binding.method
            and self.path == binding.path
            and hmac.compare_digest(self.query_sha256, binding.query_sha256)
            and hmac.compare_digest(self.body_sha256, binding.body_sha256)
        )

    def usable_for(self, binding: Binding, now: dt.datetime) -> bool:
        """Approved, unused, unexpired and bound to exactly ``binding``."""
        return self.state is ConfirmationState.APPROVED and not self.expired(now) and self.binds(binding)


def typeids_in(path: str, query: Mapping[str, str], body: Any) -> set[str]:
    """Every TypeID the request names (its path segments, query values and body strings), so the caller can resolve
    the members among them to names."""
    found = {part for part in re.split(r"[/:]", path) if _TYPEID.fullmatch(part)}
    found |= {value for value in query.values() if _TYPEID.fullmatch(value)}
    found |= {value for value in _strings(body, 0) if _TYPEID.fullmatch(value)}
    return found


def _strings(value: Any, depth: int) -> Iterator[str]:
    if depth > _MAX_DEPTH:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in cast("list[Any]", value):
            yield from _strings(item, depth + 1)
    elif isinstance(value, dict):
        for item in cast("dict[str, Any]", value).values():
            yield from _strings(item, depth + 1)


class _NotSummarizableError(Exception):
    """The body holds something the summary cannot name in full."""


def _value(value: Any, names: Mapping[str, str], depth: int) -> str:
    if depth > _MAX_DEPTH:
        raise _NotSummarizableError
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        if value in names:
            return sanitize_inline(names[value])
        if _TOKEN.fullmatch(value) or _HUMAN_ID.fullmatch(value):
            return value
        return f"a text of {len(value)} characters" if value else "an empty text"
    if isinstance(value, list):
        items = cast("list[Any]", value)
        return "[" + ", ".join(_value(item, names, depth + 1) for item in items) + "]"
    if isinstance(value, dict):
        fields = cast("dict[str, Any]", value)
        return (
            "{"
            + ", ".join(f"{_key(key)} {_value(item, names, depth + 1)}" for key, item in sorted(fields.items()))
            + "}"
        )
    raise _NotSummarizableError


def _key(key: str) -> str:
    if not _KEY.fullmatch(key):
        raise _NotSummarizableError
    return key


def _target(value: str, names: Mapping[str, str]) -> str:
    return sanitize_inline(names[value]) if value in names else value


def summarize(
    operation: str, path: str, query: Mapping[str, str], body: Any, names: Mapping[str, str] | None = None
) -> str | None:
    """What the request changes, in baton's words: the operation's phrase, the targets its path and query name,
    and every field its body sets; None when the operation is not confirmable, the query names a key the operation
    does not declare, or the summary cannot name every field within 500 characters (then the request is not
    confirmable)."""
    phrase = PHRASES.get(operation)
    if phrase is None:
        return None
    known = names or {}
    declared = QUERY_PARAMETERS.get(operation, frozenset())
    targets = [
        _target(part, known) for part in re.split(r"[/:]", path) if _TYPEID.fullmatch(part) or _HUMAN_ID.fullmatch(part)
    ]
    for key, value in sorted(query.items()):
        if key not in declared:
            return None
        if not (_TYPEID.fullmatch(value) or _HUMAN_ID.fullmatch(value) or _TOKEN.fullmatch(value)):
            return None
        targets.append(f"for {key} {_target(value, known)}")
    text = " ".join([phrase, *targets])
    if body is not None:
        if not isinstance(body, dict):
            return None
        fields = cast("dict[str, Any]", body)
        try:
            parts = [f"{_key(key)} to {_value(value, known, 1)}" for key, value in sorted(fields.items())]
        except _NotSummarizableError:
            return None
        if parts:
            text += ". Sets " + "; ".join(parts)
    text += "."
    return text if len(text) <= SUMMARY_LIMIT else None
