"""Hook answers (contracts/hooks.md "Answers", the ``HookAnswer`` schema): the server builds what an agent reads from
fixed templates.

Every slot of a template takes either baton's own words, a value through ``sanitize_inline`` (names, labels,
devices, branches, paths, keys) or a person's free text through ``frame`` (C-BE-16, TM-01). Baton's text never asks
the agent to run anything except baton's own fixed commands. The conflict part is at most 600 characters and names
at most 3 claims plus the count of the rest (R6.2); the whole text at most 1,200.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.execution.application.api import surface_of
from baton_server.shared.kernel.text import frame, sanitize_inline

ANSWER_TEXT_LIMIT = 1200
CONFLICT_TEXT_LIMIT = 600
REASON_LIMIT = 120
MAX_NAMED_CONFLICTS = 3
OPTIONS = ("wait", "request_handoff", "pick_other_work")
HOST_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "direct": "the console"}


@dataclass(frozen=True, slots=True)
class HolderInfo:
    """Who holds a claim, as the reader may see them (the contract's ``HolderSummary``). A parked claim's holder is
    its receiver member with no agent, device or session."""

    member_id: uuid.UUID | None
    display_name: str
    former: bool
    your_other_session: bool
    agent_id: uuid.UUID | None = None
    host_kind: str | None = None
    agent_label: str = ""
    device_id: uuid.UUID | None = None
    device_name: str | None = None
    device_kind: str = "local"
    device_platform: str | None = None
    session_id: uuid.UUID | None = None
    session_started_at: dt.datetime | None = None
    session_state: str | None = None

    def wire(self) -> dict[str, Any]:
        """``HolderSummary``: the person first, then their agent naming that person (R46.5), its device and its
        session with the surface it runs on."""
        member = (
            {"id": encode("mbr", self.member_id), "display_name": self.display_name, "former": self.former}
            if self.member_id is not None
            else None
        )
        return {
            "member": member,
            "your_other_session": self.your_other_session,
            "agent": {
                "id": encode("agt", self.agent_id),
                "host_kind": self.host_kind or "unknown",
                "label": self.agent_label,
                "member": member,
                "service_account": None,
            }
            if self.agent_id is not None
            else None,
            "device": {
                "id": encode("dev", self.device_id),
                "name": self.device_name or "unknown device",
                "kind": self.device_kind,
                "platform": self.device_platform,
            }
            if self.device_id is not None
            else None,
            "session": {
                "id": encode("ses", self.session_id),
                "surface": surface_of(self.host_kind or "unknown"),
                "host_kind": self.host_kind or "unknown",
                "started_at": format_time(self.session_started_at),
                "state": self.session_state or "active",
            }
            if self.session_id is not None and self.session_started_at is not None
            else None,
        }


@dataclass(frozen=True, slots=True)
class ConflictView:
    claim_id: uuid.UUID
    path: str
    holder: HolderInfo
    mode: str
    patterns: tuple[str, ...]
    granted_at: dt.datetime
    lease_end: dt.datetime
    seconds_remaining: int
    queue_length: int
    reason: str | None
    reason_author_id: uuid.UUID | None
    reason_author: str | None
    position_if_waiting: int
    overlap: str = "certain"
    carried_by: uuid.UUID | None = None
    """The pending handoff that carries the claim (``Conflict.carried_by``): the claim waits for its receiver."""
    carried_to: str | None = None
    """That handoff's receiver by name, None when the reader may not see it."""


@dataclass(frozen=True, slots=True)
class Granted:
    path: str
    claim_id: uuid.UUID
    fencing_token: int
    mode: str


@dataclass(frozen=True, slots=True)
class Lost:
    claim_id: uuid.UUID
    reason: str
    at: dt.datetime
    new_holder: HolderInfo | None
    free: bool
    what: str | None = None
    """What the claim covered, as people read it: a path claim's first pattern; None when it is not named."""
    patterns: tuple[str, ...] = ()
    """The claim's patterns (``LostClaim.patterns``); empty for a claim on a resource or one not named."""


@dataclass(frozen=True, slots=True)
class NoticeView:
    kind: str
    summary: str
    created_at: dt.datetime
    notice_id: uuid.UUID
    ref: str | None = None


@dataclass(slots=True)
class HookAnswer:
    decision: str = "allow"
    lines: list[str] = field(default_factory=list[str])
    conflicts: list[ConflictView] = field(default_factory=list[ConflictView])
    granted: list[Granted] = field(default_factory=list[Granted])
    lost: list[Lost] = field(default_factory=list[Lost])
    notices: list[NoticeView] = field(default_factory=list[NoticeView])
    lessons: list[Mapping[str, Any]] = field(default_factory=list[Mapping[str, Any]])
    session: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    coordinated: bool = True

    def text(self) -> str:
        return cut(" ".join(line for line in self.lines if line), ANSWER_TEXT_LIMIT)

    def wire(self) -> dict[str, Any]:
        """The ``HookAnswer`` schema, every field present."""
        return {
            "decision": self.decision,
            "text": self.text(),
            "conflicts": [conflict_wire(conflict) for conflict in self.conflicts],
            "options": list(OPTIONS) if self.conflicts else [],
            "granted": [
                {"path": g.path, "claim": encode("clm", g.claim_id), "fencing_token": g.fencing_token, "mode": g.mode}
                for g in self.granted
            ],
            "lost": [
                {
                    "claim": encode("clm", lost.claim_id),
                    "reason": lost.reason,
                    "at": format_time(lost.at),
                    "new_holder": lost.new_holder.wire() if lost.new_holder is not None else None,
                    "free": lost.free,
                    "patterns": list(lost.patterns),
                }
                for lost in self.lost
            ],
            "notices": [
                {
                    "id": encode("ntc", notice.notice_id),
                    "kind": notice.kind,
                    "summary": notice.summary,
                    "ref": notice.ref,
                    "created_at": format_time(notice.created_at),
                }
                for notice in self.notices
            ],
            "lessons": [dict(lesson) for lesson in self.lessons],
            "session": self.session,
            "policy": self.policy,
            "coordinated": self.coordinated,
        }


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def clock_time(moment: dt.datetime | None) -> str:
    return moment.astimezone(dt.UTC).strftime("%H:%M") if moment else "?"


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def holder_phrase(holder: HolderInfo) -> str:
    name = "your other session" if holder.your_other_session else sanitize_inline(holder.display_name)
    if holder.session_id is None and holder.host_kind is None:
        return f"{name} (reserved after a handoff)"
    host = HOST_NAMES.get(holder.host_kind or "", sanitize_inline(holder.host_kind or "an agent"))
    where = f" on {sanitize_inline(holder.device_name)}" if holder.device_name else ""
    return f"{name} ({host}{where})"


def conflict_sentence(conflict: ConflictView) -> str:
    """claims.md "Conflict answers": one claim, with the options. A claim a pending handoff carries waits for the
    handoff's receiver: the sentence names the handoff and that receiver, and offers no handoff of it."""
    minutes = max(1, conflict.seconds_remaining // 60) if conflict.seconds_remaining else 0
    if conflict.carried_by is not None:
        to = f" to {sanitize_inline(conflict.carried_to)}" if conflict.carried_to else ""
        return (
            f"baton: {sanitize_inline(conflict.path, 200)} waits in handoff {encode('hof', conflict.carried_by)}{to}, "
            f"until {clock_time(conflict.lease_end)} (in {minutes} min). Options: wait (you would be "
            f"{ordinal(conflict.position_if_waiting)}) or pick other work."
        )
    holder = holder_phrase(conflict.holder)
    reason = (
        f" for {frame(conflict.reason, conflict.reason_author or conflict.holder.display_name, None, REASON_LIMIT)}"
        if conflict.reason
        else ""
    )
    claim = encode("clm", conflict.claim_id)
    asker = (
        "your other session" if conflict.holder.your_other_session else sanitize_inline(conflict.holder.display_name)
    )
    return (
        f"baton: {sanitize_inline(conflict.path, 200)} is held by {holder} "
        f"since {clock_time(conflict.granted_at)}{reason}, "
        f"until {clock_time(conflict.lease_end)} (in {minutes} min). Options: wait (you would be "
        f"{ordinal(conflict.position_if_waiting)}), ask {asker} to hand it over (baton handoff request {claim}), "
        "or pick other work."
    )


def conflict_text(conflicts: Sequence[ConflictView]) -> str:
    """At most 3 claims and the count of the rest, at most 600 characters (R6.2)."""
    named = list(conflicts[:MAX_NAMED_CONFLICTS])
    parts = [conflict_sentence(conflict) for conflict in named]
    rest = len(conflicts) - len(named)
    text = " ".join(parts) + (f" and {rest} more" if rest else "")
    while len(text) > CONFLICT_TEXT_LIMIT and len(parts) > 1:
        parts.pop()
        rest += 1
        text = " ".join(parts) + f" and {rest} more"
    return cut(text, CONFLICT_TEXT_LIMIT)


def conflict_wire(conflict: ConflictView) -> dict[str, Any]:
    """The contract's ``Conflict``."""
    reason: dict[str, Any] | None = None
    if conflict.reason:
        author = (
            {
                "id": encode("mbr", conflict.reason_author_id),
                "display_name": conflict.reason_author or "",
                "former": False,
            }
            if conflict.reason_author_id is not None
            else None
        )
        framed = frame(conflict.reason, conflict.reason_author or "unknown", None, REASON_LIMIT)
        reason = {"text": conflict.reason, "author": author, "framed": framed}
    return {
        "claim": encode("clm", conflict.claim_id),
        "holder": conflict.holder.wire(),
        "mode": conflict.mode,
        "patterns": list(conflict.patterns),
        "reason": reason,
        "granted_at": format_time(conflict.granted_at),
        "lease_end": {"at": format_time(conflict.lease_end), "seconds_remaining": conflict.seconds_remaining},
        "queue_length": conflict.queue_length,
        "overlap": conflict.overlap,
        "carried_by": {"handoff": encode("hof", conflict.carried_by), "receiver": conflict.carried_to}
        if conflict.carried_by is not None
        else None,
    }


def _lost_claim(item: Lost) -> str:
    claim = encode("clm", item.claim_id)
    if item.what is None:
        return f"your claim {claim}"
    return f"your claim on {sanitize_inline(item.what, 200)} ({claim})"


def lost_line(lost: Sequence[Lost]) -> str:
    """Each lost claim, at most 3 and the count of the rest: what it covered, why and when it ended, and who holds
    it now (R4.9, R13.5)."""
    if not lost:
        return ""
    parts = [
        _lost_claim(item)
        + f" {item.reason} at {clock_time(item.at)}"
        + (f" and is held by {holder_phrase(item.new_holder)} now" if item.new_holder is not None else "")
        for item in lost[:3]
    ]
    more = f"; and {len(lost) - 3} more" if len(lost) > 3 else ""
    return f"baton: {'; '.join(parts)}{more}; check before editing those paths again."


def notices_line(notices: Sequence[NoticeView]) -> str:
    return " ".join(notice.summary for notice in notices)


UNCOORDINATED = "baton: this repository is not coordinated"
UNREACHABLE = "baton unreachable: working uncoordinated"
SHELL_NOTE = "shell commands that write files are not checked before they run; the git hooks catch them at commit."
