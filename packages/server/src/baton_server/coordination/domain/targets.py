"""Where a handoff's carried claims go when it is accepted (claims.md P10 step 3) and which parked claims a session
adopts (P16), as pure rules over the receiver's sessions (D63, D66, D93, D99, ADR 0029, ADR 0040).

A **coding session** can edit files (Claude Code, Codex, an SDK runner): any ``host_kind`` but ``direct`` (the CLI
outside an agent), ``console`` and ``mcp:…``. A **chat or Cowork session** is ``mcp:…``. An **agent session** is
either. A **git path claim** is a path claim in a git source (``enforcement`` enforced); every other claim is a
non-file claim.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.claims import Claim, LeaseClass
from baton_server.shared.kernel.errors import Conflict, ValidationFailed

_RECEIVING_STATES = frozenset({"active", "idle"})


class SessionClass(StrEnum):
    CODING = "coding"
    CHAT = "chat"
    NONE = "none"


def session_class(host_kind: str) -> SessionClass:
    if host_kind.startswith("mcp:"):
        return SessionClass.CHAT
    if host_kind in ("direct", "console"):
        return SessionClass.NONE
    return SessionClass.CODING


def is_connector_host(host_kind: str) -> bool:
    """A chat or Cowork session reaches baton through the connector: its non-file claims get the connector lease."""
    return session_class(host_kind) is SessionClass.CHAT


@dataclass(frozen=True, slots=True)
class SessionTarget:
    """An eligible session of the accepting member in the handoff's project: not ended, lease after the decision
    time, not the sending session (the repository filters and orders them: latest activity first)."""

    id: uuid.UUID
    host_kind: str
    state: str
    last_activity_at: dt.datetime
    started_at: dt.datetime
    source_id: uuid.UUID | None = None
    """The source the session works in (its ``place.source``): where documents of that source go first (D384)."""


@dataclass(frozen=True, slots=True)
class Targets:
    """The session that receives git path claims and the one that receives the other claims; None parks them."""

    git: uuid.UUID | None
    other: uuid.UUID | None


def _not_eligible() -> Conflict:
    return Conflict(ProblemType.SESSION_NOT_ELIGIBLE, "That session cannot receive this handoff's claims.")


def documents_source(claims: Sequence[Claim]) -> uuid.UUID | None:
    """The one source that the carried session-bound claims name, when none of them is a git path: documents,
    sections, datasets and folder paths of a single source, with the questions beside them, which name none (D384).
    None when a claim is a git path, when they name several sources, or none. A work item lock follows its member and
    does not count."""
    bound = [claim for claim in claims if claim.lease_class is not LeaseClass.MEMBER]
    if any(claim.is_git_path for claim in bound):
        return None
    sources = {claim.source_id for claim in bound if claim.source_id is not None}
    return next(iter(sources)) if len(sources) == 1 else None


def resolve_targets(
    eligible: Sequence[SessionTarget],
    *,
    calling: uuid.UUID | None,
    named: uuid.UUID | None,
    park: bool = False,
    documents_source: uuid.UUID | None = None,
) -> Targets:
    """P10 step 3. ``eligible`` is in the repository's order (latest activity first). A named session receives
    everything, or the accept answers ``session-not-eligible`` with one answer for every reason. A receiver who parks
    on purpose (``HandoffAccept.park``) keeps every claim for a later session, whatever sessions they have now; park
    and a named session exclude each other (ADR 0046).

    With no session named, claims that are no git path and name one source (``documents_source``) go to the
    receiver's latest active or idle chat or Cowork session working in that source, before any coding session and
    the calling one (D384); with no such chat, R35.12's default below applies unchanged."""
    if park:
        if named is not None:
            raise ValidationFailed(
                "Park the claims or name a session, not both.", errors=[("/park", "excludes session")]
            )
        return Targets(None, None)
    if named is not None:
        chosen = next((session for session in eligible if session.id == named), None)
        if chosen is None or chosen.host_kind == "console":  # a console sign-in is never eligible (D99)
            raise _not_eligible()
        return Targets(chosen.id, chosen.id)
    receiving = [session for session in eligible if session.state in _RECEIVING_STATES]
    coding = [session for session in receiving if session_class(session.host_kind) is SessionClass.CODING]
    chats = [session for session in receiving if session_class(session.host_kind) is SessionClass.CHAT]
    working = next((chat for chat in chats if documents_source and chat.source_id == documents_source), None)
    caller = next((session for session in receiving if session.id == calling), None)
    caller_class = session_class(caller.host_kind) if caller is not None else SessionClass.NONE
    git = caller.id if caller is not None and caller_class is SessionClass.CODING else None
    if git is None and coding:
        git = coding[0].id
    other = caller.id if caller is not None and caller_class is not SessionClass.NONE else None
    if other is None:
        other = coding[0].id if coding else (chats[0].id if chats else None)
    return Targets(git, working.id if working is not None else other)


def adoptable(claims: Sequence[Claim], *, host_kind: str, source_id: uuid.UUID | None) -> list[Claim]:
    """P16 step 2: a coding session keeps the git path claims of its own source and every non-file claim; a chat or
    Cowork session the non-file claims only; any other session adopts nothing."""
    kind = session_class(host_kind)
    if kind is SessionClass.NONE:
        return []
    return [
        claim
        for claim in claims
        if not claim.is_git_path or (kind is SessionClass.CODING and claim.source_id == source_id)
    ]
