"""The hook endpoints' work: ``postSessionEvent``, ``postGitEvent`` and ``replaySession`` (contracts/hooks.md).

Composes execution (the session, its heartbeat, lanes, notices) and coordination (checks, automatic claims,
extension by move) through their published interfaces, and builds each answer from fixed templates. One round trip
per hook event; the caller's handler holds the unit of work.
"""

from __future__ import annotations

import datetime as dt
import math
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, cast

from pyfly.container import component, service

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_protocol.paths import InvalidPathError, path_key, validate_wire_path
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import (
    VIEWER_REFUSAL,
    CheckResult,
    Claim,
    CoordinationApi,
    CoordinationPolicy,
    Enforcement,
    HandoffReceivers,
    HeldToken,
    LostToken,
    PathAnswer,
)
from baton_server.execution.application.api import (
    EndReason,
    LaneOutcome,
    PartKind,
    Session,
    SessionService,
    SessionStartRequest,
    WorkPlace,
)
from baton_server.execution.application.ports import (
    ClientEventLog,
    GitSource,
    IdentityGateway,
    KnowledgeGateway,
    ReplayCounts,
    SessionRepository,
)
from baton_server.integration.hooks.answers import (
    UNCOORDINATED,
    ConflictView,
    Granted,
    HolderInfo,
    HookAnswer,
    Lost,
    NoticeView,
    conflict_text,
    lost_line,
    notices_line,
)
from baton_server.integration.hooks.ports import CommitAuthors, HolderInbox, HookLedger
from baton_server.integration.hooks.refusals import replay_refusal
from baton_server.journal.application.api import ClientInfo, Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, RateLimited, ValidationFailed, with_aftermath
from baton_server.shared.kernel.events import ChainRef, EntryDraft, PathMention
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import NAME_LIMIT, sanitize_inline
from baton_server.shared.web.representation import rfc3339_moment

MAX_PATHS = 10_000
NAMED_PATHS = 3
"""Edited paths a replay's inbox notice names; the rest are counted (OQ-121)."""
NOTICE_LIMIT = 300
"""The characters an inbox summary keeps (the inbox cuts longer ones)."""
SHORTEST_PATH = 16
"""The shortest a named path is cut to; three of them and the fixed words always fit the limit."""
_REPLAY_NOTICE = "baton: a session edited {listed} inside your claim while it was offline"
MAX_REPLAY_EVENTS = 500
MAX_REPLAY_EVENTS_A_DAY = 10_000
"""The events one device's replays bring in a UTC day of database time, counted for every replica in the database
(``ReplayCounts``, contracts/hooks.md "Replay"): a long outage's buffer replays the rest the next day."""
CANDIDATE_LIMIT = 20
"""The most candidates an ambiguous commit names: the sessions started last (contracts/hooks.md "Git hooks")."""
CONNECTOR_TOKEN = "connector"  # noqa: S105 - a token kind, not a secret
"""The member's connector token, which a hook in a cloud presents (contracts/hooks.md "Cloud sessions")."""
CLOUD_HOSTS = ("claude-code", "codex")
"""The hosts a git hook's ``session_hint`` names whose cloud has a cloud device of the member's own (R38.8)."""
CLAIMED = ("granted", "renewed", "covered", "upgraded")
REFUSED = ("warned", "denied")


class SessionResolution(StrEnum):
    """How a git event's session was found (R13.4, contracts/hooks.md "Git hooks")."""

    NAMED = "named"
    ONLY_LIVE = "only_live"
    AMBIGUOUS = "ambiguous"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class GitSession:
    """The session a git event acts in, how it was found, and the sessions that could have made it when no one did:
    the live sessions of the member on this device on the event's source and branch, oldest start first."""

    session: Session | None
    resolution: SessionResolution
    candidates: tuple[Session, ...] = ()


def held_tokens(tokens: Sequence[Mapping[str, Any]]) -> list[HeldToken]:
    held: list[HeldToken] = []
    for token in tokens:
        try:
            held.append(HeldToken(decode(str(token["claim"]), "clm"), int(token["fencing_token"])))
        except (KeyError, ValueError, InvalidTypeIdError):
            continue
    return held


def wire_paths(
    event: Mapping[str, Any], *, move_sources: bool = True, valid: Collection[str] = frozenset()
) -> list[str]:
    """The event's paths, validated as wire paths, each once, in the order sent. A move is an edit of both its paths,
    so a check takes its source too (EC-7); the record of a done edit leaves the source out (``move_sources=False``):
    its moves name it. ``valid`` holds names already validated as wire paths, which are not validated again."""
    entries: list[Mapping[str, Any]] = event.get("paths") or []
    if len(entries) > MAX_PATHS:
        raise ValidationFailed("At most 10,000 paths per event.", slug=ProblemType.TOO_MANY_PATHS)
    paths: dict[str, None] = {}
    for index, entry in enumerate(entries):
        path = str(entry.get("path", ""))
        if path not in valid:
            try:
                validate_wire_path(path)
            except InvalidPathError as error:
                raise ValidationFailed(
                    error.detail, errors=[(f"/paths/{index}/path", error.reason)], slug=ProblemType.INVALID_PATH
                ) from error
        if move_sources or entry.get("op") != "move_from":
            paths.setdefault(path)
    return list(paths)


def branch_of(event: Mapping[str, Any]) -> str | None:
    repo = event.get("repo") or {}
    branch = repo.get("branch")
    return str(branch)[:255] if isinstance(branch, str) and branch else None


def short(value: object, limit: int = 120) -> str | None:
    return str(value)[:limit] if isinstance(value, str) and value else None


def count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**53 else None


def client_time(raw: object) -> dt.datetime | None:
    """``client.time`` as the contract types it (``HookEvent``: an RFC 3339 date-time with its offset), in UTC, read
    by ``rfc3339_moment`` as every client's time is. The CLI writes baton's six-digit form, but a time in whole
    seconds, with any fraction, in lower case or with another offset is the same moment, and a session born offline
    counts its outage from it; anything else, a time without an offset included, is no time, and so is one whose
    moment in UTC falls outside the years 1 to 9999."""
    return rfc3339_moment(raw) if isinstance(raw, str) else None


def client_info(event: Mapping[str, Any], *, outage: bool = False) -> ClientInfo:
    client = event.get("client") or {}
    return ClientInfo(seq=count(client.get("seq")), time=client_time(client.get("time")), outage=outage)


def start_request(event: Mapping[str, Any], *, connector: bool = False) -> SessionStartRequest:
    """``startSession``'s body: the hook's ``session.start`` event, or the CLI's, MCP's and the SDK's request. A start
    on the member's connector token, or one whose host says it runs in a cloud, starts a cloud session (R38.8)."""
    if "event" in event:
        host = event.get("host") or {}
        repo = event.get("repo") or {}
        source = short(host.get("source"), 20)
        return SessionStartRequest(
            host_kind=str(host.get("kind", "unknown")),
            host_session_id=short(host.get("session_id"), 200),
            host_detected=str(host.get("detected_by", "declared")),
            host_version=short(host.get("version"), 40),
            agent_label="",
            remote=short(repo.get("remote"), 2048),
            path=repo_path(repo),
            branch=branch_of(event),
            source=source,
            hooks_state="active",
            cloud=connector or host.get("cloud") is True,
        )
    repo = event.get("repo") or {}
    return SessionStartRequest(
        host_kind=str(event["host_kind"]),
        host_session_id=short(event.get("host_session_id"), 200),
        agent_label=str(event.get("agent_label") or ""),
        remote=short(repo.get("remote"), 2048),
        path=repo_path(repo),
        branch=short(repo.get("branch"), 255),
        source=short(event.get("source"), 20),
        hooks_state="active" if event.get("hooks") == "active" else "none",
        place=place_of(event.get("place")),
        project_id=decode(project, "prj") if isinstance(project := event.get("project"), str) else None,
        cloud=connector,
    )


def repo_path(repo: Mapping[str, Any]) -> str | None:
    """``repo.path``: the session's directory from the repository's root, which picks the project among the
    source's path-prefix bindings (R2.3); a wire path, refused at ``/repo/path`` otherwise. Neither stored nor
    journaled: it only resolves the project."""
    path = repo.get("path")
    if not isinstance(path, str):
        return None
    try:
        validate_wire_path(path)
    except InvalidPathError as error:
        raise ValidationFailed(
            error.detail, errors=[("/repo/path", error.reason)], slug=ProblemType.INVALID_PATH
        ) from error
    return path


def place_of(place: object) -> WorkPlace | None:
    """``SessionStartRequest.place`` (a ``WorkPlaceWrite``) as the domain's place; the body model checked its shape."""
    if not isinstance(place, Mapping):
        return None
    fields = cast("Mapping[str, Any]", place)
    source, part = fields.get("source"), fields.get("part")
    part_fields = cast("Mapping[str, Any]", part) if isinstance(part, Mapping) else None
    return WorkPlace(
        source_id=decode(source, "src") if isinstance(source, str) else None,
        part_kind=PartKind(part_fields["kind"]) if part_fields is not None else None,
        part_label=str(part_fields["label"]) if part_fields is not None else None,
    )


def policy_subset(policy: CoordinationPolicy) -> dict[str, Any]:
    """The project's effective policy the CLI caches for fail-closed decisions and local filters (``PolicySubset``)."""
    return {
        "version": max(1, policy.policy_version),
        "enforcement": policy.enforcement.value,
        "fail": "closed" if policy.fail_closed else "open",
        "auto_claim": policy.auto_claim,
        "auto_mode": policy.auto_mode.value,
        "kinds_needing_claims": list(policy.kinds_needing_claims),
        "exempt_paths": list(policy.exempt_paths),
        "shared_paths": list(policy.shared_paths),
        "path_case": "sensitive" if policy.case_sensitive else "insensitive",
        "fail_closed_contact": None,
        "cache_ttl_seconds": 300,
    }


@component
class HolderLookup:
    """Names the holders of claims for the reader: member, agent, device and session, in one read per kind."""

    def __init__(
        self, identity: IdentityGateway, sessions: SessionRepository, handoffs: HandoffReceivers | None = None
    ) -> None:
        """``handoffs`` names the receivers of the handoffs that carry claims (the handoffs context's)."""
        self._identity = identity
        self._sessions = sessions
        self._handoffs = handoffs

    async def receivers(self, principal: Principal, claims: Sequence[Claim]) -> Mapping[uuid.UUID, str | None]:
        """The receiver of each pending handoff that carries one of ``claims``, by name, in one read."""
        handoffs = {claim.carried_by_handoff_id for claim in claims if claim.carried_by_handoff_id is not None}
        if not handoffs or self._handoffs is None:
            return {}
        return await self._handoffs.receivers(principal, handoffs)

    async def holders(self, principal: Principal, claims: Sequence[Claim]) -> dict[uuid.UUID, HolderInfo]:
        session_ids = {c.holder.session_id for c in claims if c.holder.session_id is not None}
        sessions = await self._sessions.many(principal.org_id, session_ids) if session_ids else {}
        members = {c.holder.member_id for c in claims if c.holder.member_id is not None}
        names = await self._identity.members(principal.org_id, members) if members else {}
        agents = await self._identity.agents(principal.org_id, {s.agent_id for s in sessions.values()})
        devices = await self._identity.devices(
            principal.org_id, {s.device_id for s in sessions.values() if s.device_id is not None}
        )
        found: dict[uuid.UUID, HolderInfo] = {}
        for claim in claims:
            holder = claim.holder
            summary = names.get(holder.member_id) if holder.member_id is not None else None
            session = sessions.get(holder.session_id) if holder.session_id is not None else None
            agent = agents.get(session.agent_id) if session is not None else None
            device = devices.get(session.device_id) if session is not None and session.device_id else None
            mine = holder.member_id is not None and holder.member_id == principal.member_id
            found[claim.id] = HolderInfo(
                member_id=holder.member_id,
                display_name=summary.display_name if summary is not None else "another member",
                former=summary.former if summary is not None else False,
                your_other_session=mine and holder.session_id != principal.session_id,
                agent_id=session.agent_id if session is not None else None,
                host_kind=session.host_kind if session is not None else None,
                agent_label=agent.label if agent is not None else "",
                device_id=session.device_id if session is not None else None,
                device_name=device.name if device is not None else None,
                device_kind=device.kind.value if device is not None else "local",
                device_platform=device.platform if device is not None else None,
                session_id=session.id if session is not None else None,
                session_started_at=session.started_at if session is not None else None,
                session_state=session.state.value if session is not None else None,
            )
        return found


@dataclass(slots=True)
class ReplayOutcome:
    """The ``ReplayResult`` of one replay call."""

    accepted: int = 0
    duplicates: int = 0
    sessions: list[tuple[str, uuid.UUID]] = field(default_factory=list[tuple[str, uuid.UUID]])
    conflicts: list[tuple[str, list[uuid.UUID]]] = field(default_factory=list[tuple[str, list[uuid.UUID]]])
    told: dict[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID | None, list[str]]] = field(
        default_factory=dict[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID | None, list[str]]]
    )
    """Not in the answer: per holder member and claim, the claim's project and the paths the call's replayed edits
    touched inside it, told in one inbox notice when the call ends (D331, OQ-121)."""
    noticed: set[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=set[tuple[uuid.UUID, uuid.UUID]])
    """Not in the answer: the holder sessions and claims already given their session notice in this call."""

    def wire(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "sessions": [{"local_key": key, "session": encode("ses", session)} for key, session in self.sessions],
            "conflicts_after_outage": [
                {"path": path, "claims": [encode("clm", claim) for claim in claims]} for path, claims in self.conflicts
            ],
            "not_applied": [],
        }


@service
class HookService:
    def __init__(
        self,
        sessions: SessionService,
        coordination: CoordinationApi,
        journal: Journal,
        holders: HolderLookup,
        identity: IdentityGateway,
        client_events: ClientEventLog,
        knowledge: KnowledgeGateway,
        ledger: HookLedger,
        authors: CommitAuthors,
        inbox: HolderInbox,
        clock: DatabaseClock,
        replay_counts: ReplayCounts,
    ) -> None:
        self._sessions = sessions
        self._coordination = coordination
        self._journal = journal
        self._holders = holders
        self._identity = identity
        self._client_events = client_events
        self._knowledge = knowledge
        self._ledger = ledger
        self._authors = authors
        self._inbox = inbox
        self._clock = clock
        self._replay_counts = replay_counts

    async def _record(
        self, session: Session, events: Sequence[EntryDraft], trust: TrustLevel, client: ClientInfo | None = None
    ) -> None:
        if not events:
            return
        chain = ChainRef.project(session.project_id) if session.project_id else ChainRef.organization(session.org_id)
        await self._journal.record(
            session.org_id,
            chain,
            events,
            self._sessions.attribution_of(session, trust),
            project_id=session.project_id,
            client=client,
        )

    @staticmethod
    def session_answer(session: Session, now: dt.datetime) -> dict[str, Any]:
        return {
            "id": encode("ses", session.id),
            "state": session.state.value,
            "lease_end": {"at": format_time(session.lease_end), "seconds_remaining": session.seconds_remaining(now)},
        }

    # -- session events ------------------------------------------------------------------------------------------

    async def handle(self, principal: Principal, session_id: uuid.UUID, event: Mapping[str, Any]) -> HookAnswer:
        """One canonical hook event of a session the caller acts in (C-BE-12, ``SessionService.binds``): the session
        token's own, or a session of the device token's device. A delegated token or a console caller naming its
        member's laptop session is refused like an unknown id, so the journal never names the laptop's agent for what
        it posts. Each client sequence counts once."""
        name = str(event.get("event", ""))
        session = await self._sessions.own(principal, session_id)
        if not session.live or not self._sessions.binds(principal, session):
            raise NotFound("session")
        principal = self._session_principal(principal, session)
        answer = HookAnswer(coordinated=session.project_id is not None)
        seq = count((event.get("client") or {}).get("seq"))
        if seq is not None:
            await self._client_events.seen(principal.org_id, session.id, seq, name)
        if name == "session.end":
            ended = await self._sessions.end(principal, session.id, reason=EndReason.HOST_END)
            answer.session = self.session_answer(ended, ended.ended_at or await self._clock.now())
            return answer
        host = event.get("host") or {}
        session = await self._sessions.heartbeat(
            principal,
            session.id,
            activity=True,
            branch=branch_of(event),
            turn_started_at=await self._clock.now() if name == "turn.start" else None,
        )
        now = session.last_heartbeat_at
        await self._sessions.count_activity(session, now)
        if host.get("kind") == "unknown" and event.get("unknown_keys"):
            await self._unknown_payload(principal, session, host, name, event["unknown_keys"])
        if not answer.coordinated:
            answer.lines.append(UNCOORDINATED)
        elif name == "edit.intent":
            await self._edit_intent(principal, session, event, answer)
        elif name == "edit.done":
            await self._edit_done(principal, session, event, client_info(event))
        if name == "turn.end" and event.get("usage"):
            await self._usage(session, event["usage"], principal.trust)
        elif name == "agent.start" and host.get("agent_id"):
            await self._sessions.start_lane(
                principal,
                session.id,
                label=short(host.get("agent_type")) or "sub-agent",
                agent_type=short(host.get("agent_type")),
                host_agent_id=str(host["agent_id"])[:200],
            )
        elif name == "agent.stop" and host.get("agent_id"):
            await self._sessions.end_lane_by_host(principal, session, str(host["agent_id"])[:200], LaneOutcome.DONE)
        notices = await self._sessions.take_notices(principal.org_id, session.id)
        answer.notices = [NoticeView(n.kind, n.summary, n.created_at, n.id, n.ref) for n in notices]
        if answer.notices:
            answer.lines.append(notices_line(answer.notices))
        answer.session = self.session_answer(session, now)
        if session.project_id is not None:
            answer.policy = policy_subset(await self._coordination.policy_for(principal.org_id, session.project_id))
        return answer

    async def _unknown_payload(
        self, principal: Principal, session: Session, host: Mapping[str, Any], name: str, keys: Sequence[object]
    ) -> None:
        """R12.6: an unknown host's top-level key names, never their values."""
        payload = {
            "host_kind": "unknown",
            "event": str(host.get("event_name", name))[:100],
            "keys": [str(key)[:100] for key in keys][:200],
        }
        await self._record(
            session, [EntryDraft("hook.unknown_payload", "session", session.id, payload)], principal.trust
        )

    async def _usage(self, session: Session, usage: Mapping[str, Any], trust: TrustLevel) -> None:
        payload = {
            "model": short(usage.get("model")),
            "input_tokens": count(usage.get("input_tokens")),
            "output_tokens": count(usage.get("output_tokens")),
        }
        await self._record(session, [EntryDraft("usage.reported", "session", session.id, payload)], trust)

    async def _edit_intent(
        self, principal: Principal, session: Session, event: Mapping[str, Any], answer: HookAnswer
    ) -> None:
        paths = wire_paths(event)
        if not paths or session.source_id is None or session.project_id is None:
            return
        policy = await self._coordination.policy_for(principal.org_id, session.project_id)
        result = await self._coordination.check(
            principal,
            source_id=session.source_id,
            branch=session.branch,
            paths=paths,
            held_tokens=held_tokens(event.get("held_tokens") or []),
            auto_claim=policy.auto_claim,
        )
        await self._apply_check(principal, session, policy, result, answer, decide=True)
        answer.lessons = list(
            await self._knowledge.recall_bodies(principal, session_id=session.id, paths=paths, kind_of_work=None)
        )[:3]

    async def _apply_check(
        self,
        principal: Principal,
        session: Session | None,
        policy: CoordinationPolicy,
        result: CheckResult,
        answer: HookAnswer,
        *,
        decide: bool,
        capped: bool = True,
    ) -> None:
        # Each path is checked under its own project's policy (claims.md P2): the check says whether a project that
        # enforces has a conflict or a refused claim among its paths, whichever project the answer's policy names.
        # A cloud session's host hooks only advise (its cap); its git hooks are not ``capped`` and enforce (R38.8).
        advises = capped and session is not None and session.enforcement_cap == "advise"
        enforce = result.enforcement is Enforcement.ENFORCE and not advises
        conflicts: list[tuple[str, Claim]] = []
        for checked in result.paths:
            if checked.answer is PathAnswer.CONFLICT:
                conflicts.extend((checked.path, claim) for claim in checked.claims)
        for claimed in result.claimed:
            claim = claimed.claim
            path = claim.patterns[0].text if claim.patterns else ""
            # A warned edit inside another's claim still holds the intent claim it was granted (R8.3).
            if claimed.outcome.value in (*CLAIMED, "warned") and claim.fencing_token is not None:
                answer.granted.append(Granted(path, claim.id, claim.fencing_token, claim.mode.value))
            if claimed.outcome.value in REFUSED:
                conflicts.extend((path, other) for other in claimed.conflicts)
        now = result.checked_at or await self._clock.now()
        answer.lost = await self._lost(principal, result.lost, now)
        if answer.lost:
            answer.lines.append(lost_line(answer.lost))
        if result.viewer_refused:
            # A viewer's edit intent claimed nothing (ADR 0048): it answers as a refused claim does.
            answer.lines.insert(0, f"baton: {VIEWER_REFUSAL}")
            if decide:
                answer.decision = "deny" if enforce else "warn"
        if not conflicts:
            return
        unique = _unique(conflicts)
        claims = [claim for _, claim in unique]
        holders = await self._holders.holders(principal, claims)
        receivers = await self._holders.receivers(principal, claims)
        lengths = await self._coordination.queue_lengths(principal, claims)
        views = [
            _conflict_view(path, claim, holders[claim.id], now, lengths.get(claim.id, 0), receivers)
            for path, claim in unique
        ]
        answer.conflicts = views
        answer.lines.insert(0, conflict_text(views))
        if not decide:
            return
        answer.decision = "deny" if enforce else "warn"
        if enforce and session is not None:
            events = [
                EntryDraft(
                    "edit.inside_foreign_claim",
                    "session",
                    session.id,
                    {"path": view.path, "claims": [view.claim_id], "level": "enforce", "decision": "denied"},
                    paths=_edited(session, view.path, policy),
                )
                for view in views
            ]
            await self._record(session, events, principal.trust)

    async def _lost(self, principal: Principal, lost: Sequence[LostToken], now: dt.datetime) -> list[Lost]:
        """Each held token the check found no longer held: why, when, and who holds the paths now (R4.9)."""
        successors = [item.successor for item in lost if item.successor is not None]
        holders = await self._holders.holders(principal, successors) if successors else {}
        return [
            Lost(
                item.claim_id,
                item.reason if item.reason in ("expired", "broken", "transferred", "released") else "released",
                item.at or now,
                holders.get(item.successor.id) if item.successor is not None else None,
                item.successor is None,
                item.what,
                item.patterns,
            )
            for item in lost
        ]

    async def _edit_done(
        self,
        principal: Principal,
        session: Session,
        event: Mapping[str, Any],
        client: ClientInfo,
        *,
        replayed: bool = False,
    ) -> list[str]:
        """``tool.recorded`` with paths, git blob hashes, outcome and duration, never contents (R9.7); a live move
        inside the holder's own claim extends it (P11), a replayed one never does (P15)."""
        if session.source_id is None or session.project_id is None:
            return []
        paths = wire_paths(event, move_sources=False)
        done = event.get("done") or {}
        moves: list[tuple[str, str]] = []
        for index, move in enumerate(done.get("moves") or []):
            moved = (str(move.get("from", "")), str(move.get("to", "")))
            for side, path in zip(("from", "to"), moved, strict=True):
                try:
                    validate_wire_path(path)
                except InvalidPathError as error:
                    raise ValidationFailed(
                        error.detail,
                        errors=[(f"/done/moves/{index}/{side}", error.reason)],
                        slug=ProblemType.INVALID_PATH,
                    ) from error
            moves.append(moved)
        hashes = done.get("content_hashes") or {}
        policy = await self._coordination.policy_for(principal.org_id, session.project_id)
        mentions = tuple(
            PathMention(
                session.source_id, path, "/".join(path_key(path, case_sensitive=policy.case_sensitive)), "edited"
            )
            for path in paths
        )
        tool = event.get("tool") or {}
        payload = {
            "tool": short(tool.get("name")) or "unknown",
            "paths": paths,
            "content_hashes": [str(hashes[path]) for path in paths if isinstance(hashes.get(path), str)],
            "outcome": "error" if done.get("outcome") == "error" else "ok",
            "duration_ms": count(done.get("duration_ms")) or 0,
            "tool_use_id": short((event.get("host") or {}).get("tool_use_id")),
            "moves": [{"from": a, "to": b} for a, b in moves],
            "branch": session.branch,
        }
        recorded = EntryDraft("tool.recorded", "session", session.id, payload, paths=mentions)
        await self._record(session, [recorded], TrustLevel.REPLAYED if replayed else principal.trust, client)
        if moves and not replayed:
            await self._coordination.extend_by_move(principal, source_id=session.source_id, moves=moves)
        return paths

    # -- git hooks -----------------------------------------------------------------------------------------------

    async def git_event(self, principal: Principal, event: Mapping[str, Any]) -> HookAnswer:
        """``commit.intent`` and ``push.intent``: the paths against others' claims (R13.3), the caller's own claims
        counting only through its own session (C-BE-13); ``commit.done`` records the commit (R13.5), and
        ``push.intent`` the pushed commits no hook recorded (hooks.md "Pushed commits"). The remote finds
        the commit's source whatever its bindings, whole or by path prefixes (R2.3); it is not coordinated only when
        no source has that remote or none of its live bindings names a project the caller may see (R2.4)."""
        name = str(event.get("event", ""))
        remote = str((event.get("repo") or {}).get("remote", ""))
        branch = branch_of(event)
        names = committed_names(event)
        source = await self._sessions.git_source(principal, remote, names) if remote else None
        answer = HookAnswer(coordinated=source is not None)
        if source is None:
            answer.lines.append(UNCOORDINATED)
            return answer
        principal = await self._git_caller(principal, event)
        found = await self._git_session(principal, event, source.source_id)
        session = found.session
        if name == "commit.done":
            await self._commit_done(principal, found, event, source, branch or "")
            return answer
        if found.resolution is SessionResolution.AMBIGUOUS:
            answer.lines.append(
                f"baton: {len(found.candidates)} live sessions of yours match this repository and branch; "
                "set BATON_SESSION to say which one is committing."
            )
        policy = await self._coordination.policy_for(principal.org_id, _policy_project(session, source, names))
        checker = self._session_principal(principal, session)
        # Held tokens are the hinted session's (hooks.md "Git hooks"): read only when the hint names the session the
        # commit acts in, so an ignored hint's tokens never answer that session's live claims as lost.
        named = found.resolution is SessionResolution.NAMED
        result = await self._coordination.check(
            checker,
            source_id=source.source_id,
            branch=branch or (session.branch if session else None),
            paths=wire_paths(event, valid=frozenset(names)),
            held_tokens=held_tokens(event.get("held_tokens") or []) if named else [],
        )
        await self._apply_check(checker, session, policy, result, answer, decide=True, capped=False)
        if name == "push.intent":
            await self._pushed_commits(principal, event, source, names, branch or "")
        answer.policy = policy_subset(policy)
        if session is not None:
            answer.session = self.session_answer(session, result.checked_at or await self._clock.now())
        return answer

    async def _git_caller(self, principal: Principal, event: Mapping[str, Any]) -> Principal:
        """The git hooks of a cloud send the member's connector token (contracts/hooks.md "Cloud sessions"): the event
        acts on the member's cloud device for the host its hint names, so it finds the cloud session the hint names,
        and what it records is reported, trust ``cloud_reported``. A hint that names no such host keeps the
        connector's device, still reported. Any other token acts as it is."""
        if principal.token_kind != CONNECTOR_TOKEN:
            return principal
        host = (event.get("session_hint") or {}).get("host_kind")
        if host in CLOUD_HOSTS:
            return await self._identity.cloud_principal(principal, host_kind=str(host))
        return replace(principal, trust=TrustLevel.CLOUD_REPORTED)

    async def _git_session(
        self, principal: Principal, event: Mapping[str, Any], source_id: uuid.UUID | None
    ) -> GitSession:
        """R13.4: the hinted session when the caller acts in it (``SessionService.binds``) and it works on the
        commit's own source; else the only live session of this member on this device on that source and branch;
        else, with two or more of them, none, and they are the candidates. The commit's source (its remote's) decides
        where it belongs, never the hint: a hinted session on another source is ignored, so a hint cannot move a
        commit, its check or its paths elsewhere. A caller with no device (a delegated token, the console) never takes
        on a device's session, and a remote baton does not coordinate has no candidate."""
        hint = (event.get("session_hint") or {}).get("session")
        if isinstance(hint, str):
            try:
                session = await self._sessions.own(principal, decode(hint, "ses"))
            except (InvalidTypeIdError, NotFound):
                session = None
            if (
                session is not None
                and session.live
                and session.source_id == source_id
                and self._sessions.binds(principal, session)
            ):
                return GitSession(session, SessionResolution.NAMED)
        if principal.member_id is None or source_id is None:
            return GitSession(None, SessionResolution.NONE)
        branch = branch_of(event)
        live = await self._sessions.presence(principal, project_id=None, member_id=principal.member_id)
        candidates = sorted(
            (
                s
                for s in live
                if self._sessions.binds(principal, s)
                and s.source_id == source_id
                and (branch is None or s.branch == branch)
            ),
            key=lambda s: (s.started_at, s.id),
        )
        if not candidates:
            return GitSession(None, SessionResolution.NONE)
        if len(candidates) == 1:
            return GitSession(candidates[0], SessionResolution.ONLY_LIVE)
        return GitSession(None, SessionResolution.AMBIGUOUS, tuple(candidates))

    @staticmethod
    def _session_principal(principal: Principal, session: Session | None) -> Principal:
        """The check runs as the session, so its own claims count as its own (C-BE-13)."""
        return principal if session is None else SessionService.acting_in(principal, session)

    async def _commit_done(
        self, principal: Principal, found: GitSession, event: Mapping[str, Any], source: GitSource, branch: str
    ) -> None:
        """One commit result per project the commit belongs to (hooks.md "Git hooks"): the session's, naming every
        path a binding covers in a project the caller may see; without a session, the project that binds the source
        whole, or in a source split by prefixes one unattributed result per covering project naming only its paths,
        none for a path no binding covers (D950)."""
        commit = event.get("commit") or {}
        sha = commit.get("sha")
        if not isinstance(sha, str):
            raise ValidationFailed("commit.done names its commit.", errors=[("/commit", "required")])
        digest = commit.get("author_email_sha256")
        author = await self._authors.member_of(principal.org_id, digest) if isinstance(digest, str) else None
        entries: list[Any] = event.get("paths") or []
        covered = [path for path in committed_names(event) if path in source.path_projects]
        session = found.session
        whole = session.project_id if session is not None and session.project_id is not None else source.project_id
        # The commit is a result of the work its session was doing (R33.2); a commit with no session is no one's.
        work = await self._sessions.current_activity(session) if session is not None and whole is not None else None
        groups: dict[uuid.UUID, list[str]] = {}
        if whole is not None:
            groups[whole] = covered
        else:
            for path in covered:
                groups.setdefault(source.path_projects[path], []).append(path)
        for project_id, paths in groups.items():
            policy = await self._coordination.policy_for(principal.org_id, project_id)
            # One mention per path key, the first name kept: where case does not count, README.md and readme.md are
            # one path, and the journal holds a path once per entry and role.
            by_key: dict[str, str] = {}
            for path in paths:
                by_key.setdefault("/".join(path_key(path, case_sensitive=policy.case_sensitive)), path)
            committed = tuple(PathMention(source.source_id, path, key, "committed") for key, path in by_key.items())
            await self._ledger.record_commit(
                principal,
                session=session if whole is not None else None,
                project_id=project_id,
                source_id=source.source_id,
                branch=branch,
                sha=sha,
                parents=[str(parent) for parent in commit.get("parents") or []],
                paths_changed=len(entries) if whole is not None else len(committed),
                author_member_id=author,
                session_resolution=found.resolution.value,
                session_candidates=[candidate.id for candidate in found.candidates[-CANDIDATE_LIMIT:]],
                committed=committed,
                activity_id=work.id if work is not None else None,
                step_id=work.step_id if work is not None else None,
            )

    async def _pushed_commits(
        self, principal: Principal, event: Mapping[str, Any], source: GitSource, names: Sequence[str], branch: str
    ) -> None:
        """The commits ``push.intent`` names that have no live commit result in its source, queued for the ledger to
        record shortly after the batch answers, as unattributed commit results (hooks.md "Pushed commits"): no session
        and no author, whoever pushes it, in the project that binds the source whole, else the project of the event's
        first covered path. One statement skips the commits recorded or queued already, so a commit a hook recorded,
        and every batch and retry of one push, queues nothing again, and the batch never waits for the recording."""
        pushed: list[Any] = (event.get("push") or {}).get("commits") or []
        commits = list(dict.fromkeys(sha for sha in pushed if isinstance(sha, str)))
        project_id = _policy_project(None, source, names)
        if project_id is None or not commits:
            return
        await self._ledger.queue_pushed_commits(
            principal, project_id=project_id, source_id=source.source_id, branch=branch, shas=commits
        )

    # -- outage replay -------------------------------------------------------------------------------------------

    async def replay(self, principal: Principal, batch: Mapping[str, Any]) -> ReplayOutcome:
        """P15 and hooks.md "Replay": from the device the token names only (C-BE-14); each event once by
        (session, client sequence); recorded with trust ``replayed`` and ``outage: true``; never a grant or an
        extension of a claim, nor of a session's lease; each replayed edit inside a claim granted to someone else
        after the session's last contact is a ``conflict.after_outage`` with a notice to its holder (R8.11, R8.12)."""
        sessions: list[Mapping[str, Any]] = batch.get("sessions") or []
        total = sum(len(entry.get("events") or []) + (1 if entry.get("start") else 0) for entry in sessions)
        if total > MAX_REPLAY_EVENTS:
            raise ValidationFailed("At most 500 events per replay call.", errors=[("/sessions", f"{total} events")])
        device_id = await self._check_device(principal, str(batch.get("install_id_hash", "")))
        if await self._replay_counts.today(principal.org_id, device_id) >= MAX_REPLAY_EVENTS_A_DAY:
            raise await self._too_many_today()
        outcome = ReplayOutcome()
        for index, entry in enumerate(sessions):
            session, outage_from = await self._replay_session(principal, entry)
            outcome.sessions.append((str(entry["local_key"]), session.id))
            if index == 0 and batch.get("gap"):
                await self._gap(session, batch["gap"])
            for replayed in entry.get("events") or []:
                await self._replay_event(principal, session, replayed, outage_from, outcome)
        # The starts and the events the call recorded, not its duplicates: a call that takes the device's day past
        # its bound is refused whole, and its unit rolls back with everything it wrote, this count included.
        brought = outcome.accepted + sum(1 for entry in sessions if entry.get("start"))
        if await self._replay_counts.add(principal.org_id, device_id, brought) > MAX_REPLAY_EVENTS_A_DAY:
            raise await self._too_many_today()
        await self._tell_holders(principal.org_id, outcome)
        return outcome

    async def _too_many_today(self) -> RateLimited:
        """429 until the next UTC midnight of database time, when the device's count starts again."""
        now = await self._clock.now()
        midnight = dt.datetime.combine(now.astimezone(dt.UTC).date() + dt.timedelta(days=1), dt.time(), dt.UTC)
        return RateLimited(
            max(1, math.ceil((midnight - now).total_seconds())),
            detail="A device replays at most 10,000 events a day; replay the rest after midnight UTC.",
        )

    async def _tell_holders(self, org_id: uuid.UUID, outcome: ReplayOutcome) -> None:
        """One inbox notice per holder member and claim for the whole call, naming the edited paths in baton's fixed
        words, the first three and how many more (D331, OQ-121): a long outage never floods the holder."""
        for (member_id, claim_id), (project_id, paths) in outcome.told.items():
            summary = replay_notice(paths)
            await self._inbox.tell(org_id, member_id, claim_id=claim_id, project_id=project_id, summary=summary)

    async def _check_device(self, principal: Principal, install_id_hash: str) -> uuid.UUID:
        """The replaying device: the token's own, active, and the installation the batch names."""
        if principal.device_id is None:
            raise Forbidden("A replay comes from a registered device.")
        device = (await self._identity.devices(principal.org_id, [principal.device_id])).get(principal.device_id)
        expected = device.install_id_hash.hex() if device is not None and device.install_id_hash else None
        if device is not None and device.status.value == "active" and expected == install_id_hash:
            return principal.device_id
        reason = "revoked device" if device is not None and device.status.value != "active" else "another installation"
        refusal = Forbidden(f"baton refuses a replay from {reason}.")
        raise with_aftermath(refusal, lambda: self._journal_refusal(principal, reason))

    async def _journal_refusal(self, principal: Principal, reason: str) -> None:
        """``access.refused`` for a refused replay, in a unit of its own after the refusal rolled back (EC-15)."""
        target = principal.device_id or principal.org_id
        await self._journal.record(
            principal.org_id,
            ChainRef.organization(principal.org_id),
            [replay_refusal(target, reason)],
            principal.attribution(),
        )

    async def _replay_session(self, principal: Principal, entry: Mapping[str, Any]) -> tuple[Session, dt.datetime]:
        """The session a buffered local session's events belong to: the named one when it is the device's; for a call
        that brings no start, the live session its host session has, as it is; else the one its start creates or
        resumes now; and the time the outage started for it. A session the start creates is
        born offline and keeps the start its device buffered, between the outage buffer's 7 days before it and its own
        start (``Session.start``), so the later calls of a replay split over several calls, which bring no start,
        count from it too (D456). The buffered start counts to the session's active time as every start does (R36.1),
        at the time its device buffered it."""
        named = entry.get("server_session")
        if isinstance(named, str):
            try:
                session = await self._sessions.own(principal, decode(named, "ses"))
            except (InvalidTypeIdError, NotFound):
                raise NotFound("session") from None
            return session, await self._last_contact(session, entry.get("events") or [])
        buffered = entry.get("start")
        start = buffered or next(iter(entry.get("events") or []), None)
        if start is None:
            raise ValidationFailed("A local session replays its start or its events.", errors=[("/sessions", "empty")])
        request = replace(start_request({**start, "event": "session.start"}), outage_from=client_info(start).time)
        if not buffered:  # a later call of a split replay: the session its first call started, never renewed
            live = await self._sessions.live_host_session(principal, request)
            if live is not None:
                return live, await self._last_contact(live, entry.get("events") or [])
        started = await self._sessions.start(principal, request)
        if buffered:
            await self._count_buffered(started.session, buffered)
        return started.session, await self._last_contact(started.session, entry.get("events") or [])

    async def _count_buffered(self, session: Session, event: Mapping[str, Any]) -> None:
        """R36.1 for a replayed start or event at the time its device buffered it, never after the replay's arrival,
        and only while its session lived, so a replay naming a session cannot count time before its start or after its
        end; one without that time adds none, and the ledger adds nothing for one older than the replay bound."""
        buffered_at = client_info(event).time
        if buffered_at is None:
            return
        now = await self._clock.now()
        at = min(buffered_at, now)
        if session.lived_at(at, now):
            await self._sessions.count_activity(session, at)

    async def _last_contact(self, session: Session, events: Sequence[Mapping[str, Any]]) -> dt.datetime:
        """When the outage began for the session: the arrival of its last live event before the buffered ones, in
        database time; else, for a session born offline, the outage start its replay's first call kept; else its
        start. Never ``last_seen_at``: the call whose probe ended the outage reaches baton before the replay it
        spawned and is itself a heartbeat (ADR 0037), so it would move the start past every claim granted
        meanwhile."""
        fallback = session.outage_from or session.started_at
        sequences = [seq for event in events if (seq := count((event.get("client") or {}).get("seq"))) is not None]
        if not sequences:
            return fallback
        received = await self._client_events.received_before(session.org_id, session.id, min(sequences))
        return received or fallback

    async def _gap(self, session: Session, gap: Mapping[str, Any]) -> None:
        payload = {
            "dropped_events": count(gap.get("dropped_events")) or 0,
            "from_seq": count(gap.get("from_seq")) or 0,
            "to_seq": count(gap.get("to_seq")) or 0,
        }
        await self._record(
            session, [EntryDraft("outage.gap_recorded", "session", session.id, payload)], TrustLevel.REPLAYED
        )

    async def _replay_event(
        self,
        principal: Principal,
        session: Session,
        event: Mapping[str, Any],
        outage_from: dt.datetime,
        outcome: ReplayOutcome,
    ) -> None:
        name = str(event.get("event", ""))
        seq = count((event.get("client") or {}).get("seq"))
        # Marked replayed, so a later call of the same replay does not take it for the session's last contact.
        if seq is not None and not await self._client_events.seen(
            principal.org_id, session.id, seq, name, replayed=True
        ):
            outcome.duplicates += 1
            return
        outcome.accepted += 1
        if name != "session.end":
            # The event's client row, written above, holds a key share lock on the session's row, so a live event's
            # unit holding that row (its heartbeat) commits first and the replay places its intervals around the live
            # ones.
            await self._count_buffered(session, event)
        if name == "edit.done":
            paths = await self._edit_done(principal, session, event, client_info(event, outage=True), replayed=True)
            await self._after_outage(principal, session, paths, outage_from, outcome)
        elif name == "turn.end" and event.get("usage"):
            await self._usage(session, event["usage"], TrustLevel.REPLAYED)
        elif name == "session.end" and session.live:
            await self._sessions.end_session(session, reason=EndReason.HOST_END, attribution=self._replayed(session))

    def _replayed(self, session: Session) -> Attribution:
        return self._sessions.attribution_of(session, TrustLevel.REPLAYED)

    async def _after_outage(
        self,
        principal: Principal,
        session: Session,
        paths: Sequence[str],
        outage_from: dt.datetime,
        outcome: ReplayOutcome,
    ) -> None:
        if session.source_id is None or not paths:
            return
        result = await self._coordination.check(
            self._session_principal(principal, session), source_id=session.source_id, branch=session.branch, paths=paths
        )
        now = result.checked_at or await self._clock.now()
        policy = await self._coordination.policy_for(principal.org_id, session.project_id)
        for checked in result.paths:
            if checked.answer is not PathAnswer.CONFLICT:
                continue
            fresh = [c for c in checked.claims if c.granted_at is not None and c.granted_at > outage_from]
            if not fresh:
                continue
            outcome.conflicts.append((checked.path, [claim.id for claim in fresh]))
            payload = {
                "path": checked.path,
                "claims": [claim.id for claim in fresh],
                "outage_from": format_time(outage_from),
                "outage_to": format_time(now),
            }
            conflict = EntryDraft(
                "conflict.after_outage", "session", session.id, payload, paths=_edited(session, checked.path, policy)
            )
            await self._record(session, [conflict], TrustLevel.REPLAYED)
            for claim in fresh:
                holder_session = claim.holder.session_id
                if holder_session is not None and (holder_session, claim.id) not in outcome.noticed:
                    outcome.noticed.add((holder_session, claim.id))  # one notice per claim, not per path
                    await self._sessions.add_notice(
                        principal.org_id,
                        holder_session,
                        "conflict_after_outage",
                        "baton: a session edited inside your claim while it was offline",
                        encode("clm", claim.id),
                    )
                if claim.holder.member_id is not None:  # the person too: a quiet session never reads it (D331)
                    _, edited = outcome.told.setdefault((claim.holder.member_id, claim.id), (claim.project_id, []))
                    if checked.path not in edited:
                        edited.append(checked.path)


def replay_notice(paths: Sequence[str]) -> str:
    """The holder's inbox notice of a replay's edits inside one claim: the first ``NAMED_PATHS`` paths cleaned inline
    and how many more, in baton's fixed words, within the inbox's ``NOTICE_LIMIT`` characters. The named paths share
    the room the words leave, each cut to the longest common length that fits (at most ``NAME_LIMIT``), so the count
    and the sentence's end are never cut off."""
    shown = list(paths[:NAMED_PATHS])
    rest = f" and {len(paths) - len(shown)} more" if len(paths) > len(shown) else ""
    room = NOTICE_LIMIT - len(_REPLAY_NOTICE.format(listed=""))
    listed = ""
    for limit in range(NAME_LIMIT, SHORTEST_PATH - 1, -1):
        names = [sanitize_inline(path, limit) for path in shown]
        last = rest if rest or len(names) == 1 else f" and {names.pop()}"
        listed = ", ".join(names) + last
        if len(listed) <= room:
            break
    return _REPLAY_NOTICE.format(listed=listed)


def committed_names(event: Mapping[str, Any]) -> list[str]:
    """The event's paths that are wire paths, each once, in the order sent; an odd one is left out, never refused,
    so a remote baton does not coordinate answers before any path is validated (R2.4)."""
    entries: list[Any] = event.get("paths") or []
    if len(entries) > MAX_PATHS:
        raise ValidationFailed("At most 10,000 paths per event.", slug=ProblemType.TOO_MANY_PATHS)
    names = (str(entry.get("path", "")) for entry in entries if isinstance(entry, Mapping))
    return list(dict.fromkeys(name for name in names if _is_wire_path(name)))


def _policy_project(session: Session | None, source: GitSource, paths: Sequence[str]) -> uuid.UUID | None:
    """The project whose policy a git event's answer gives: the session's; without one, the project that binds the
    source whole, else the project of the first path, in the order sent, that a binding covers; None, the
    organization's policy, when no binding covers any."""
    if session is not None and session.project_id is not None:
        return session.project_id
    if source.project_id is not None:
        return source.project_id
    return next((source.path_projects[path] for path in paths if path in source.path_projects), None)


def _is_wire_path(path: str) -> bool:
    """Whether a name is a wire path the journal can index; an odd one is still recorded, only not by path (a
    post-commit hook never blocks, hooks.md)."""
    try:
        validate_wire_path(path)
    except InvalidPathError:
        return False
    return True


def _edited(session: Session, path: str, policy: CoordinationPolicy) -> tuple[PathMention, ...]:
    """The path an edit named, as ``journal_paths`` indexes it (role ``edited``, keyed by the project's case rule),
    so ``listJournalEntries`` finds the entry by path; nothing for a session outside a source or a name that is not
    a wire path (a refused claim's pattern)."""
    if session.source_id is None or not _is_wire_path(path):
        return ()
    key = "/".join(path_key(path, case_sensitive=policy.case_sensitive))
    return (PathMention(session.source_id, path, key, "edited"),)


def _unique(conflicts: Sequence[tuple[str, Claim]]) -> list[tuple[str, Claim]]:
    seen: set[uuid.UUID] = set()
    unique: list[tuple[str, Claim]] = []
    for path, claim in conflicts:
        if claim.id not in seen:
            seen.add(claim.id)
            unique.append((path, claim))
    return unique


def _conflict_view(
    path: str,
    claim: Claim,
    holder: HolderInfo,
    now: dt.datetime,
    queue_length: int,
    receivers: Mapping[uuid.UUID, str | None] | None = None,
) -> ConflictView:
    """``now`` is the database time of the check: remaining lease time never comes from the process clock.
    ``queue_length`` claims wait for the claim already, so a caller who waits comes after them. ``receivers`` names
    the receiver of the handoff that carries the claim, if one does."""
    carried = claim.carried_by_handoff_id
    granted = claim.granted_at or now
    end = claim.effective_end() or granted
    reason = claim.reason.text if claim.reason is not None else None
    author = claim.reason.author_member_id if claim.reason is not None else None
    return ConflictView(
        claim_id=claim.id,
        path=path,
        holder=holder,
        mode=claim.mode.value,
        patterns=tuple(pattern.text for pattern in claim.patterns),
        granted_at=granted,
        lease_end=end,
        seconds_remaining=max(0, int((end - now).total_seconds())),
        queue_length=queue_length,
        reason=reason,
        reason_author_id=author,
        reason_author=holder.display_name if reason and author == holder.member_id else None,
        position_if_waiting=queue_length + 1,
        carried_by=carried,
        carried_to=(receivers or {}).get(carried) if carried is not None else None,
    )
