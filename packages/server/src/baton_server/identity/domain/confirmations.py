"""Person confirmations (ADR 0047, D169): what one is, when it may be used, and what the person reads of it.

A device token's write that a token an agent holds could not make waits for its person: baton records a pending
confirmation of that exact request (member, device, operation, method, path, the sorted query string's digest and
the RFC 8785 body digest), valid five minutes by the database's clock, at most five pending per member. The person
approves or declines it in the console; the retried request uses an approved one once.

The summary the person reads is baton's own words: a fixed phrase per operation, the target its path and query name,
and every field the body sets. Values the requester chose as free text are never shown, only how long they are;
the ids of the kinds in ``NAMED_KINDS`` read as their records' names where the confirming member may read them, and
any other id as the id. A record's name is the one text a person or an agent chose that the summary shows, so it
stands in « » after ``sanitize_inline()``, which turns « and » into single angle quotation marks, and can never
read as baton's words; baton's own words around it (a token's kind, an away period's days) and ids stand bare. A
body key that is not a contract field name, or a query key that is not one of the operation's declared query
parameters, makes the request not confirmable, so no other text the requester chose reaches the summary. When names
make the summary longer than 500 characters, it names every target by its id instead; a request whose every change
does not fit in 500 characters even so is not confirmable.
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

# The kinds of id (TypeID prefixes) the confirmable operations take that the caller reads as names for the summary,
# each only where the confirming member may read the record: identity's members, away periods, agents, service
# accounts, delegations, tokens, devices and teams; the portfolio's projects, milestones and initiatives; execution's
# runs, steps, sessions and lanes; the ledger's results and checks. The inbox's requests and inbox items keep their ids.
NAMED_KINDS: Final = frozenset(
    {
        "mbr",
        "awy",
        "agt",
        "sva",
        "dlg",
        "tok",
        "dev",
        "team",
        "prj",
        "mst",
        "ini",
        "run",
        "stp",
        "ses",
        "lan",
        "res",
        "chk",
    }
)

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


@dataclass(frozen=True, slots=True)
class Name:
    """A record as a summary names it: the part a person or an agent chose (``chosen``: a member's, a device's, a
    run's name) apart from baton's own words around it (``before`` and ``after``: a token's kind, a delegation's
    "to", an away period's days); ``chosen`` is None when baton's words name the record whole."""

    chosen: str | None
    before: str = ""
    after: str = ""

    @classmethod
    def words(cls, text: str) -> Name:
        """A record baton's own words name whole: an away period's days, a session's host."""
        return cls(None, text)

    def shown(self) -> str:
        """The chosen part in « » after ``sanitize_inline()``, which turns « and » into single angle quotation marks,
        so no name can close its quote and go on as baton's words; baton's words bare around it:
        ``(device, «ana-mbp»)``."""
        quoted = f"«{sanitize_inline(self.chosen)}»" if self.chosen is not None else ""
        return f"{sanitize_inline(self.before)}{quoted}{sanitize_inline(self.after)}"


def token_name(kind: str, device: str | None) -> Name:
    """A token as the summary names it: its kind and its device, ``(session, «ana-mbp»)``; its kind alone when it
    has no device, ``(connector)``."""
    return Name(device, f"({kind}, ", ")") if device else Name.words(f"({kind})")


def host_name(host_kind: str, after: str = "") -> Name:
    """The program an agent or a session runs in, as the summary names it: its host kind, baton's words, bare
    (``claude-code``); an MCP client's, ``mcp:`` bare and the rest, which the client chose, in « »
    (``mcp:«reporting-desk»``)."""
    client = host_kind.removeprefix("mcp:")
    return Name(client, "mcp:", after) if client != host_kind else Name.words(f"{host_kind}{after}")


def delegation_name(service_account: str) -> Name:
    """A delegation as the summary names it: the service account it lets act, ``to «Reporting»``."""
    return Name(service_account, "to ")


def away_name(starts_on: dt.date, ends_on: dt.date) -> Name:
    """An away period as the summary names it: its days, ``from 2027-01-04 to 2027-01-08``."""
    return Name.words(f"from {starts_on.isoformat()} to {ends_on.isoformat()}")


class _NotSummarizableError(Exception):
    """The body holds something the summary cannot name in full."""


def _value(value: Any, names: Mapping[str, Name], depth: int) -> str:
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
            return names[value].shown()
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


def _target(value: str, names: Mapping[str, Name]) -> str:
    return names[value].shown() if value in names else value


def summarize(
    operation: str, path: str, query: Mapping[str, str], body: Any, names: Mapping[str, Name] | None = None
) -> str | None:
    """What the request changes, in baton's words: the operation's phrase, the targets its path and query name,
    and every field its body sets, each id as its name in ``names``; None when the operation is not confirmable, the
    query names a key the operation does not declare, or the summary cannot name every field within 500 characters
    (then the request is not confirmable). When the names make it longer than 500 characters, the whole summary is
    built again with every id in it as the id, a target's or a field's, never a mix of names and ids and never a
    name cut to fit, so a requester who lengthens a name it may set cannot make the request not confirmable."""
    named = _summary(operation, path, query, body, names or {})
    if named is None or len(named) <= SUMMARY_LIMIT:
        return named
    by_id = _summary(operation, path, query, body, {}) if names else None
    return by_id if by_id is not None and len(by_id) <= SUMMARY_LIMIT else None


def _summary(operation: str, path: str, query: Mapping[str, str], body: Any, known: Mapping[str, Name]) -> str | None:
    phrase = PHRASES.get(operation)
    if phrase is None:
        return None
    declared = QUERY_PARAMETERS.get(operation, frozenset())
    # The path's targets are set apart by commas, so two names never run together: "in run «Survey», step 1 «collect»".
    path_targets = [
        _target(part, known) for part in re.split(r"[/:]", path) if _TYPEID.fullmatch(part) or _HUMAN_ID.fullmatch(part)
    ]
    targets = [", ".join(path_targets)] if path_targets else []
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
    return text + "."
