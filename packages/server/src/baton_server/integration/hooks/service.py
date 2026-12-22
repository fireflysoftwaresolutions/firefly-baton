"""The hook endpoints' work: ``postSessionEvent``, ``postGitEvent`` and ``replaySession`` (contracts/hooks.md).

Composes execution (the session, its heartbeat, lanes, notices) and coordination (checks, automatic claims,
extension by move) through their published interfaces, and builds each answer from fixed templates. One round trip
per hook event; the caller's handler holds the unit of work.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from pyfly.container import component, service

from baton_protocol.canonical import format_time, parse_time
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
    IdentityGateway,
    KnowledgeGateway,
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
from baton_server.integration.hooks.ports import CommitAuthors, HookLedger
from baton_server.journal.application.api import ClientInfo, Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed, with_aftermath
from baton_server.shared.kernel.events import ChainRef, EntryDraft, PathMention
from baton_server.shared.kernel.principal import Principal

MAX_PATHS = 10_000
MAX_REPLAY_EVENTS = 500
CLAIMED = ("granted", "renewed", "covered", "upgraded")
REFUSED = ("warned", "denied")


def held_tokens(tokens: Sequence[Mapping[str, Any]]) -> list[HeldToken]:
    held: list[HeldToken] = []
    for token in tokens:
        try:
            held.append(HeldToken(decode(str(token["claim"]), "clm"), int(token["fencing_token"])))
        except (KeyError, ValueError, InvalidTypeIdError):
            continue
    return held


def wire_paths(event: Mapping[str, Any]) -> list[str]:
    """The event's paths, validated as wire paths, each once; a move's source is not edited."""
    entries: list[Mapping[str, Any]] = event.get("paths") or []
    if len(entries) > MAX_PATHS:
        raise ValidationFailed("At most 10,000 paths per event.", slug=ProblemType.TOO_MANY_PATHS)
    paths: list[str] = []
    for index, entry in enumerate(entries):
        path = str(entry.get("path", ""))
        try:
            validate_wire_path(path)
        except InvalidPathError as error:
            raise ValidationFailed(
                error.detail, errors=[(f"/paths/{index}/path", error.reason)], slug=ProblemType.INVALID_PATH
            ) from error
        if path not in paths and entry.get("op") != "move_from":
            paths.append(path)
    return paths


def branch_of(event: Mapping[str, Any]) -> str | None:
    repo = event.get("repo") or {}
    branch = repo.get("branch")
    return str(branch)[:255] if isinstance(branch, str) and branch else None


def short(value: object, limit: int = 120) -> str | None:
    return str(value)[:limit] if isinstance(value, str) and value else None


def count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**53 else None


def client_info(event: Mapping[str, Any], *, outage: bool = False) -> ClientInfo:
    client = event.get("client") or {}
    when: dt.datetime | None = None
    raw = client.get("time")
    if isinstance(raw, str):
        try:
            when = parse_time(raw)
        except ValueError:
            when = None
    return ClientInfo(seq=count(client.get("seq")), time=when, outage=outage)


def start_request(event: Mapping[str, Any]) -> SessionStartRequest:
    """``startSession``'s body: the hook's ``session.start`` event, or the CLI's, MCP's and the SDK's request."""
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
            branch=branch_of(event),
            source=source,
            hooks_state="active",
        )
    repo = event.get("repo") or {}
    return SessionStartRequest(
        host_kind=str(event["host_kind"]),
        host_session_id=short(event.get("host_session_id"), 200),
        agent_label=str(event.get("agent_label") or ""),
        remote=short(repo.get("remote"), 2048),
        branch=short(repo.get("branch"), 255),
        source=short(event.get("source"), 20),
        hooks_state="active" if event.get("hooks") == "active" else "none",
        place=place_of(event.get("place")),
        project_id=decode(project, "prj") if isinstance(project := event.get("project"), str) else None,
    )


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

    def __init__(self, identity: IdentityGateway, sessions: SessionRepository) -> None:
        self._identity = identity
        self._sessions = sessions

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
        clock: DatabaseClock,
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
        self._clock = clock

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
        """One canonical hook event of the caller's own session (C-BE-12); each client sequence counts once."""
        name = str(event.get("event", ""))
        session = await self._sessions.own(principal, session_id)
        if not session.live:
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
        await self._ledger.record_activity(session, item_id=None, at=now)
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
    ) -> None:
        enforce = policy.enforcement is Enforcement.ENFORCE and (session is None or session.enforcement_cap != "advise")
        conflicts: list[tuple[str, Claim]] = []
        for checked in result.paths:
            if checked.answer is PathAnswer.CONFLICT:
                conflicts.extend((checked.path, claim) for claim in checked.claims)
        for claimed in result.claimed:
            claim = claimed.claim
            path = claim.patterns[0].text if claim.patterns else ""
            if claimed.outcome.value in CLAIMED and claim.fencing_token is not None:
                answer.granted.append(Granted(path, claim.id, claim.fencing_token, claim.mode.value))
            elif claimed.outcome.value in REFUSED:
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
        lengths = await self._coordination.queue_lengths(principal, claims)
        views = [
            _conflict_view(path, claim, holders[claim.id], now, lengths.get(claim.id, 0)) for path, claim in unique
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
        paths = wire_paths(event)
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
        counting only through its own session (C-BE-13); ``commit.done`` records the commit (R13.5)."""
        name = str(event.get("event", ""))
        repo = event.get("repo") or {}
        branch = branch_of(event)
        session, candidates = await self._git_session(principal, event)
        project = await self._sessions_project(principal, session, str(repo.get("remote", "")))
        answer = HookAnswer(coordinated=project is not None)
        if project is None:
            answer.lines.append(UNCOORDINATED)
            return answer
        project_id, source_id = project
        if name == "commit.done":
            await self._commit_done(principal, session, event, project_id, source_id, branch or "")
            return answer
        if session is None and candidates > 1:
            answer.lines.append(
                f"baton: {candidates} live sessions of yours match this repository and branch; "
                "set BATON_SESSION to say which one is committing."
            )
        policy = await self._coordination.policy_for(principal.org_id, project_id)
        checker = self._session_principal(principal, session)
        result = await self._coordination.check(
            checker,
            source_id=source_id,
            branch=branch or (session.branch if session else None),
            paths=wire_paths(event),
            held_tokens=held_tokens(event.get("held_tokens") or []),
        )
        await self._apply_check(checker, session, policy, result, answer, decide=True)
        answer.policy = policy_subset(policy)
        if session is not None:
            answer.session = self.session_answer(session, result.checked_at or await self._clock.now())
        return answer

    async def _git_session(self, principal: Principal, event: Mapping[str, Any]) -> tuple[Session | None, int]:
        """R13.4: the hinted session when it is the caller's; else the only live session of this member on this
        device whose branch matches; otherwise none, with the number of candidates."""
        hint = (event.get("session_hint") or {}).get("session")
        if isinstance(hint, str):
            try:
                session = await self._sessions.own(principal, decode(hint, "ses"))
            except (InvalidTypeIdError, NotFound):
                session = None
            if session is not None and session.live:
                return session, 1
        if principal.member_id is None:
            return None, 0
        branch = branch_of(event)
        live = await self._sessions.presence(principal, project_id=None, member_id=principal.member_id)
        candidates = [
            s
            for s in live
            if (principal.device_id is None or s.device_id == principal.device_id)
            and (branch is None or s.branch == branch)
            and s.source_id is not None
        ]
        return (candidates[0], 1) if len(candidates) == 1 else (None, len(candidates))

    async def _sessions_project(
        self, principal: Principal, session: Session | None, remote: str
    ) -> tuple[uuid.UUID, uuid.UUID] | None:
        if session is not None and session.project_id is not None and session.source_id is not None:
            return session.project_id, session.source_id
        resolved = await self._sessions.resolve_project(principal, remote) if remote else None
        if resolved is None or resolved.source_id is None:
            return None
        return resolved.project_id, resolved.source_id

    @staticmethod
    def _session_principal(principal: Principal, session: Session | None) -> Principal:
        """The check runs as the session, so its own claims count as its own (C-BE-13)."""
        if session is None or principal.session_id == session.id:
            return principal
        return dataclasses.replace(principal, session_id=session.id, agent_id=session.agent_id)

    async def _commit_done(
        self,
        principal: Principal,
        session: Session | None,
        event: Mapping[str, Any],
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        branch: str,
    ) -> None:
        commit = event.get("commit") or {}
        sha = commit.get("sha")
        if not isinstance(sha, str):
            raise ValidationFailed("commit.done names its commit.", errors=[("/commit", "required")])
        digest = commit.get("author_email_sha256")
        author = await self._authors.member_of(principal.org_id, digest) if isinstance(digest, str) else None
        await self._ledger.record_commit(
            principal,
            session=session,
            project_id=project_id,
            source_id=source_id,
            branch=branch,
            sha=sha,
            parents=[str(parent) for parent in commit.get("parents") or []],
            paths_changed=len(event.get("paths") or []),
            author_member_id=author,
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
        await self._check_device(principal, str(batch.get("install_id_hash", "")))
        outcome = ReplayOutcome()
        for index, entry in enumerate(sessions):
            session, outage_from = await self._replay_session(principal, entry)
            outcome.sessions.append((str(entry["local_key"]), session.id))
            if index == 0 and batch.get("gap"):
                await self._gap(session, batch["gap"])
            for replayed in entry.get("events") or []:
                await self._replay_event(principal, session, replayed, outage_from, outcome)
        return outcome

    async def _check_device(self, principal: Principal, install_id_hash: str) -> None:
        if principal.device_id is None:
            raise Forbidden("A replay comes from a registered device.")
        device = (await self._identity.devices(principal.org_id, [principal.device_id])).get(principal.device_id)
        expected = device.install_id_hash.hex() if device is not None and device.install_id_hash else None
        if device is not None and device.status.value == "active" and expected == install_id_hash:
            return
        reason = "revoked device" if device is not None and device.status.value != "active" else "another installation"
        refusal = Forbidden(f"baton refuses a replay from {reason}.")
        raise with_aftermath(refusal, lambda: self._journal_refusal(principal, reason))

    async def _journal_refusal(self, principal: Principal, reason: str) -> None:
        """``access.refused`` for a refused replay, in a unit of its own after the refusal rolled back (EC-15)."""
        payload = {"operation": "replaySession", "reason": "forbidden", "target_type": "device", "detail": reason[:60]}
        target = principal.device_id or principal.org_id
        await self._journal.record(
            principal.org_id,
            ChainRef.organization(principal.org_id),
            [EntryDraft("access.refused", "device", target, payload)],
            principal.attribution(),
        )

    async def _replay_session(self, principal: Principal, entry: Mapping[str, Any]) -> tuple[Session, dt.datetime]:
        """The session a buffered local session's events belong to: the named one when it is the device's, else the
        one its start creates or resumes now; and the time the outage started for it."""
        named = entry.get("server_session")
        if isinstance(named, str):
            try:
                session = await self._sessions.own(principal, decode(named, "ses"))
            except (InvalidTypeIdError, NotFound):
                raise NotFound("session") from None
            return session, session.last_seen_at
        start = entry.get("start") or next(iter(entry.get("events") or []), None)
        if start is None:
            raise ValidationFailed("A local session replays its start or its events.", errors=[("/sessions", "empty")])
        request = start_request({**start, "event": "session.start"})
        started = await self._sessions.start(principal, request)
        outage_from = client_info(start).time or started.session.started_at
        return started.session, min(outage_from, started.session.started_at)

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
        if seq is not None and not await self._client_events.seen(principal.org_id, session.id, seq, name):
            outcome.duplicates += 1
            return
        outcome.accepted += 1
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
            await self._record(
                session, [EntryDraft("conflict.after_outage", "session", session.id, payload)], TrustLevel.REPLAYED
            )
            for claim in fresh:
                if claim.holder.session_id is not None:
                    await self._sessions.add_notice(
                        principal.org_id,
                        claim.holder.session_id,
                        "conflict_after_outage",
                        "baton: a session edited inside your claim while it was offline",
                        encode("clm", claim.id),
                    )


def _unique(conflicts: Sequence[tuple[str, Claim]]) -> list[tuple[str, Claim]]:
    seen: set[uuid.UUID] = set()
    unique: list[tuple[str, Claim]] = []
    for path, claim in conflicts:
        if claim.id not in seen:
            seen.add(claim.id)
            unique.append((path, claim))
    return unique


def _conflict_view(path: str, claim: Claim, holder: HolderInfo, now: dt.datetime, queue_length: int) -> ConflictView:
    """``now`` is the database time of the check: remaining lease time never comes from the process clock.
    ``queue_length`` claims wait for the claim already, so a caller who waits comes after them."""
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
    )
