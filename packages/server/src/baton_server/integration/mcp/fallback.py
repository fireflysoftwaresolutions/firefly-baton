"""The live board as text, for hosts that do not render MCP Apps: the text part of ``baton_status`` (R38.12), in the
shape and words of docs/design/mcp-app.md "Text fallback", so the text and the board say the same thing.

At most 2,000 characters (R29.4), the conflict part within the 600 of R6.2:

1. ``baton · <project> (<key>) · updated <time> <zone>``, the time in the member's time zone, the zone named once.
2. Notices taken for the session, then the hooks note, as the session's own lines.
3. ``Needs you: …`` and its lines in the board's order: the reader's own conflicts, then who waits on the reader now,
   then what ends first (handoffs by their expiry, approvals); ``Nothing waits for you.`` when nothing does.
4. ``Who works in <project> (<people> people, <sessions> sessions):``, the reader's sessions first, at most 5 lines,
   then ``N more sessions`` (AC-168).
5. Where to open the board.

Every name, title, label, place and path goes through ``sanitize_inline()``; every reason and note a person or agent
wrote through ``frame()``, with its author. Tool names are given where the agent can act.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from baton_server.integration.mcp.text import (
    BRIEFING_LIMIT,
    CONFLICT_LIMIT,
    Lines,
    handoff_claims,
    long_name,
    member_name,
    name,
    quoted,
    resource_label,
)
from baton_server.shared.web.representation import rfc3339_moment

SHOWN_SESSIONS = 5
LISTED_MORE = 3
HOSTS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "mcp:claude-ai": "Claude",
    "mcp:claude-desktop": "Claude Desktop",
    "mcp:chatgpt": "ChatGPT",
    "mcp:claude-code": "Claude Code",
    "mcp:codex": "Codex",
    "mcp:vscode": "VS Code",
}


@dataclass(frozen=True, slots=True)
class Waiter:
    """Another holder's waiting claim queued behind one the reader holds."""

    waiting: Mapping[str, Any]
    held: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class BoardView:
    """What the text says, read for one ``baton_status`` call."""

    now: dt.datetime
    zone: str
    project: Mapping[str, Any] | None
    me: str | None
    """The reader's ``mbr_`` id."""
    session: str | None
    """The calling session's ``ses_`` id: this chat."""
    this: Mapping[str, Any] | None = None
    """The calling session's ``Session``."""
    sessions: Sequence[Mapping[str, Any]] = ()
    claims: Sequence[Mapping[str, Any]] = ()
    conflicts: Sequence[Mapping[str, Any]] = ()
    own: Sequence[Mapping[str, Any]] = ()
    """The claims the calling session holds or waits for (the reader's, without a session), by id."""
    waiting_mine: Sequence[Mapping[str, Any]] = ()
    """The reader's own waiting claims, the subjects of ``conflicts``."""
    waiters: Sequence[Waiter] = ()
    handoffs: Sequence[Mapping[str, Any]] = ()
    approvals: Sequence[Mapping[str, Any]] = ()
    inbox_open: int = 0
    inbox_more: bool = False
    """The inbox holds more open items than the one page ``inbox_open`` counted."""
    notices: Sequence[Mapping[str, Any]] = ()
    hooks_note: str | None = None
    console: str = ""
    handoff_titles: Mapping[str, Sequence[str]] = field(default_factory=dict[str, Sequence[str]])
    """The titles of the first work items each handoff carries, by the handoff's id."""
    held_counts: Mapping[str, int] = field(default_factory=dict[str, int])
    """How many claims each listed session holds, by its ``ses_`` id, when ``claims`` carries only its first few."""


def zone_of(value: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(value or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):  # OSError: a name too long for a file name
        return ZoneInfo("UTC")


def parse_time(value: object) -> dt.datetime | None:
    """A time of baton's answers, or an ``{at}`` holding one, as its moment in UTC; None for anything else."""
    if isinstance(value, Mapping):
        value = cast("Mapping[str, Any]", value).get("at")
    return rfc3339_moment(value) if isinstance(value, str) else None


def clock(value: object, zone: str) -> str:
    """A time as the reader's clock shows it: ``10:42``."""
    at = parse_time(value)
    return at.astimezone(zone_of(zone)).strftime("%H:%M") if at is not None else "-"


def zone_label(now: dt.datetime, zone: str) -> str:
    return now.astimezone(zone_of(zone)).tzname() or zone


def in_minutes(value: object, now: dt.datetime) -> str:
    """``in 28 min`` or ``in 15 h``, from the database's time."""
    at = parse_time(value)
    if at is None:
        return "-"
    minutes = max(1, round((at - now).total_seconds() / 60))
    return f"in {minutes} min" if minutes < 120 else f"in {round(minutes / 60)} h"


def first_name(member: object) -> str:
    full = member_name(member)
    return full.split(" ", 1)[0] if full else full


def host_label(session: Mapping[str, Any]) -> str:
    """``Codex on ben-xps``, ``Claude``: the host as people call it and the device it runs on."""
    kind = str(session.get("host_kind") or "")
    host = HOSTS.get(kind) or name(kind.removeprefix("mcp:") or "an agent", 40)
    device = cast("Mapping[str, Any]", session.get("device") or {})
    if kind.startswith("mcp:"):
        return host
    if device.get("kind") == "cloud":
        return f"{host} on the web"
    return f"{host} on {name(device['name'], 40)}" if device.get("name") else host


def place_of(session: Mapping[str, Any]) -> str | None:
    place = cast("Mapping[str, Any]", session.get("place") or {})
    source = cast("Mapping[str, Any]", place.get("source") or {}).get("name")
    if source:
        return f"in {name(source, 80)}"
    return name(session.get("branch"), 80) if session.get("branch") else None


def part_phrase(claim: Mapping[str, Any]) -> str:
    """What a claim covers, as the needs-you lines say it: ``3 Fees by country, a section of EU fee report.docx``."""
    resource = cast("Mapping[str, Any]", claim.get("resource") or {})
    if resource.get("kind") == "doc_part":
        part = cast("Mapping[str, Any]", resource.get("part") or {})
        label = part.get("label") or part.get("path") or part.get("sheet") or part.get("id")
        document = resource.get("document") or resource.get("uri")
        if label and document:
            return f"{name(label, 80)}, a section of {name(document, 80)}"
    return resource_label(claim, 160)


def short_label(claim: Mapping[str, Any]) -> str:
    """A claim in a session's line: a document's part by its label, anything else as ``resource_label`` says."""
    resource = cast("Mapping[str, Any]", claim.get("resource") or {})
    if resource.get("kind") == "doc_part":
        part = cast("Mapping[str, Any]", resource.get("part") or {})
        label = part.get("label") or part.get("path") or part.get("sheet") or part.get("id")
        if label:
            return name(label, 60)
    return resource_label(claim, 80)


def holder_of(claim: Mapping[str, Any]) -> Mapping[str, Any]:
    return cast("Mapping[str, Any]", claim.get("holder") or {})


def session_id_of(claim: Mapping[str, Any]) -> str | None:
    session = cast("Mapping[str, Any]", holder_of(claim).get("session") or {})
    value = session.get("id")
    return str(value) if value else None


def conflict_lines(view: BoardView) -> list[str]:
    lines: list[str] = []
    subject = resource_label(view.waiting_mine[0], 160) if view.waiting_mine else None
    for conflict in view.conflicts:
        holder = holder_of(conflict)
        patterns = ", ".join(str(pattern) for pattern in cast("list[Any]", conflict.get("patterns") or []))
        how = host_label({"host_kind": cast("Mapping[str, Any]", holder.get("agent") or {}).get("host_kind"),
                          "device": holder.get("device")})  # fmt: skip
        lines.append(
            f"Conflict: {subject or name(patterns, 120)} is held by {member_name(holder.get('member'))} "
            f"({how}, {name(patterns, 120)}) since {clock(conflict.get('granted_at'), view.zone)}, until "
            f"{clock(conflict.get('lease_end'), view.zone)} ({in_minutes(conflict.get('lease_end'), view.now)})."
        )
        if conflict.get("reason"):
            lines.append(f"Reason: {quoted(conflict['reason'], 160)}")
        queue = int(conflict.get("queue_length") or 0)
        waiting = "Nobody waiting" if queue == 0 else f"{queue} waiting"
        place = "you would be first" if queue == 0 else f"you would be number {queue + 1}"
        lines.append(
            f"{waiting}. Options: wait ({place}), ask {first_name(holder.get('member'))} to hand it over "
            "(baton_request_handoff), or pick other work."
        )
    return lines


def waiter_lines(view: BoardView) -> list[str]:
    lines: list[str] = []
    for waiter in view.waiters:
        who = holder_of(waiter.waiting).get("member")
        position = int(waiter.waiting.get("queue_position") or 1)
        line = "first in line" if position == 1 else f"number {position} in line"
        lines.append(
            f"{member_name(who)} waits for {part_phrase(waiter.held)} that you hold; {line} since "
            f"{clock(waiter.waiting.get('requested_at'), view.zone)}."
        )
        if waiter.waiting.get("reason"):
            lines.append(f"{first_name(who)}'s note: {quoted(waiter.waiting['reason'], 200)}")
        lines.append(
            f"Options: hand it over (baton_handoff to {member_name(who)} with that claim), or answer not yet "
            f"(baton_answer); {first_name(who)} stays {line}."
        )
    return lines


def handoff_lines(view: BoardView, this_session: str) -> list[str]:
    lines: list[str] = []
    for handoff in sorted(view.handoffs, key=lambda found: str(found.get("expires_at") or "")):
        sender = cast("Mapping[str, Any]", handoff.get("sender") or {})
        count, claims = handoff_claims(cast("list[Mapping[str, Any]]", handoff.get("claims") or []))
        titles = [name(title, 60) for title in view.handoff_titles.get(str(handoff.get("id")), ())[:2]]
        carried = f"with {' and '.join(titles)} and " if titles else ""
        answer = (
            f"accept with the session that gets the claims, by default {this_session}; or decline with a reason"
            if count
            else "accept, or decline with a reason"
        )
        lines.append(
            f"Handoff for you: from {member_name(sender.get('member'))}, {carried}{claims}, expires "
            f"{clock(handoff.get('expires_at'), view.zone)} ({in_minutes(handoff.get('expires_at'), view.now)}). "
            f"Answer with baton_handoff_respond ({answer})."
        )
    return lines


def approval_lines(view: BoardView) -> list[str]:
    if not view.approvals:
        return []
    lines = [sentence(long_name(item.get("summary"), 300)) for item in view.approvals]
    lines.append(f"An approval needs its evidence: review it in baton, {view.console}/inbox")
    return lines


def noun(count: int, word: str) -> str:
    return "" if count == 0 else f"a {word}" if count == 1 else f"{count} {word}s"


def needs_count(view: BoardView) -> str:
    """``a conflict and a handoff`` when only those wait, else ``2 things``."""
    conflicts, handoffs = len(view.conflicts), len(view.handoffs)
    total = conflicts + len(view.waiters) + handoffs + len(view.approvals)
    if total == conflicts + handoffs and total <= 2:
        return " and ".join(part for part in (noun(conflicts, "conflict"), noun(handoffs, "handoff")) if part)
    return "1 thing" if total == 1 else f"{total} things"


def sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else text + "."


def is_mine(view: BoardView, session: Mapping[str, Any]) -> bool:
    return cast("Mapping[str, Any]", session.get("member") or {}).get("id") == view.me


def session_line(view: BoardView, session: Mapping[str, Any]) -> str:
    mine = is_mine(view, session)
    who = "You" if mine else member_name(session.get("member"))
    parts = [host_label(session) + (", this chat" if session.get("id") == view.session else "")]
    parts.append(name(session.get("state")))
    place = place_of(session)
    if place:
        parts.append(place)
    activity = cast("Mapping[str, Any] | None", session.get("current_activity"))
    if activity and activity.get("title"):
        parts.append(name(activity["title"], 100))
    own = [claim for claim in view.claims if session_id_of(claim) == session.get("id")]
    held = [claim for claim in own if claim.get("state") == "granted"]
    waits = [claim for claim in own if claim.get("state") == "waiting"]
    holding = max(len(held), view.held_counts.get(str(session.get("id")), 0))
    tail: list[str] = []
    verb = "hold" if mine else "holds"
    if session.get("state") == "stale" and held:
        lapse = min(str(cast("Mapping[str, Any]", claim.get("lease_end") or {}).get("at") or "") for claim in held)
        owner = "Your" if mine else f"{member_name(session.get('member'))}'s"
        tail.append(f"{owner} claim on {short_label(held[0])} lapses at {clock(lapse, view.zone)}")
    elif holding > 2:
        tail.append(f"{verb} {holding} claims")
    elif held:
        modes = ", ".join(dict.fromkeys(name(claim.get("mode")) for claim in held))
        tail.append(f"{verb} {' and '.join(short_label(claim) for claim in held)}" + (f" ({modes})" if mine else ""))
    for claim in waits[:1]:
        position = int(claim.get("queue_position") or 1)
        tail.append(f"waits for {short_label(claim)} ({'first' if position == 1 else f'number {position}'})")
    return f"- {who}: {', '.join(parts)}" + ("; " + "; ".join(tail) if tail else "")


def ordered_sessions(view: BoardView) -> list[Mapping[str, Any]]:
    """The reader's sessions first (this chat first of them), then everyone else's, live before stale; another
    person's idle session only in the count of the rest."""

    def rank(session: Mapping[str, Any]) -> tuple[int, int, int]:
        mine = cast("Mapping[str, Any]", session.get("member") or {}).get("id") == view.me
        return (
            0 if mine else 1,
            0 if session.get("id") == view.session else 1,
            1 if session.get("state") == "stale" else 0,
        )

    return sorted(view.sessions, key=rank)


def shown_sessions(view: BoardView) -> list[Mapping[str, Any]]:
    """The sessions the text gives a line of their own: the reader's, then the others that are not idle, at most
    ``SHOWN_SESSIONS``; the claims the text reads are only theirs."""
    ordered = ordered_sessions(view)
    return [item for item in ordered if item.get("state") != "idle" or is_mine(view, item)][:SHOWN_SESSIONS]


def fallback_text(view: BoardView, budget: int = BRIEFING_LIMIT) -> str:
    project = view.project or {}
    title = (
        f"{name(project.get('name'), 80)} ({name(project.get('key'), 80)})" if project else "your work in every project"
    )
    lines = Lines(min(budget, BRIEFING_LIMIT)).add(
        f"baton · {title} · updated {clock(view.now.isoformat(), view.zone)} {zone_label(view.now, view.zone)}"
    )
    if view.notices:
        lines.add("Notices: " + " ".join(long_name(notice.get("summary"), 300) for notice in view.notices))
    if view.session is None:
        lines.add("No live session: start one with baton_session before you claim or hand over work.")
    if view.hooks_note:
        lines.add(view.hooks_note)
    conflict = Lines(CONFLICT_LIMIT).extend(conflict_lines(view)).text()
    this = view.this or next((item for item in view.sessions if item.get("id") == view.session), None)
    this_session = host_label(this) if this is not None else "this session"
    needs = [*([conflict] if conflict else []), *waiter_lines(view), *handoff_lines(view, this_session)]
    needs += approval_lines(view)
    if needs:
        lines.add(f"Needs you: {needs_count(view)}.").extend(needs)
    else:
        lines.add("Nothing waits for you.")
    if view.own:
        lines.add(
            "Your claims (baton_renew, baton_release): "
            + ", ".join(f"{name(claim.get('id'))} {short_label(claim)}" for claim in view.own)
            + "."
        )
    others = view.inbox_open - len(view.approvals) - len(view.handoffs)
    if others > 0 or view.inbox_more:
        counted = f"{max(others, 0)} or more" if view.inbox_more else f"{others} more"
        lines.add(f"{counted} open in your inbox (baton_inbox).")
    if project:
        sessions = ordered_sessions(view)
        people = len({str(cast("Mapping[str, Any]", item.get("member") or {}).get("id")) for item in sessions})
        if sessions:
            lines.add(f"Who works in {name(project.get('name'), 80)} ({people} people, {len(sessions)} sessions):")
            shown = shown_sessions(view)
            lines.extend(session_line(view, session) for session in shown)
            rest = [item for item in sessions if item not in shown]
            if rest:
                listed = "; ".join(
                    f"{member_name(item.get('member'))}, {host_label(item)}, {name(item.get('state'))}"
                    for item in rest[:LISTED_MORE]
                )
                count = f"{len(rest)} more session" + ("s" if len(rest) > 1 else "")
                lines.add(
                    f"{count}: {listed}" + (f" and {len(rest) - LISTED_MORE} others" if len(rest) > LISTED_MORE else "")
                )
        else:
            lines.add(f"No one works in {name(project.get('name'), 80)} right now.")
        lines.add(
            "Open the board in a host that shows apps, or the console: "
            f"{view.console}/board?project={name(project.get('key'), 120)}"
        )
    return lines.text()
