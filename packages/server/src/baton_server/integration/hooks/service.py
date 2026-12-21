"""The hook endpoints' orchestration: ``postSessionEvent``, ``replaySession`` and ``postGitEvent`` (contracts/hooks.md).

Composes execution (the session, its heartbeat, lanes, notices) and coordination (checks, automatic claims,
extension by move) through their published interfaces and builds the answer from fixed templates. The hook start
path is light: one round trip per hook event, answered here.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from baton_protocol.canonical import format_time, parse_time
from baton_protocol.ids import InvalidTypeIdError, decode
from baton_protocol.paths import InvalidPathError, path_key, validate_wire_path
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import (
    CheckResult,
    Claim,
    CoordinationApi,
    CoordinationPolicy,
    Enforcement,
    HeldToken,
    PathAnswer,
)
from baton_server.execution.application.api import LaneOutcome, Session, SessionService
from baton_server.identity.application.api import Device, MemberSummary
from baton_server.integration.hooks.answers import (
    SHELL_NOTE,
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
from baton_server.journal.application.api import ClientInfo, Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, PathMention
from baton_server.shared.kernel.principal import Principal

MAX_PATHS = 10_000
MAX_REPLAY_EVENTS = 500
MAX_REPLAY_SESSIONS = 50
EDIT_EVENTS = ("edit.intent", "edit.done")


def _held(tokens: Sequence[Mapping[str, Any]]) -> list[HeldToken]:
    held: list[HeldToken] = []
    for token in tokens:
        try:
            held.append(HeldToken(decode(str(token["claim"]), "clm"), int(token["fencing_token"])))
        except (KeyError, ValueError, InvalidTypeIdError):
            continue
    return held


def _paths(event: Mapping[str, Any]) -> list[str]:
    entries = event.get("paths") or []
    if len(entries) > MAX_PATHS:
        raise ValidationFailed("At most 10,000 paths per event.", slug=ProblemType.TOO_MANY_PATHS)
    paths: list[str] = []
    for index, entry in enumerate(entries):
        path = str(entry.get("path", ""))
        try:
            validate_wire_path(path)
        except InvalidPathError as error:
            raise ValidationFailed(
                error.detail, errors=[(f"/paths/{index}", error.reason)], slug=ProblemType.INVALID_PATH
            ) from error
        if path not in paths and entry.get("op") != "move_from":
            paths.append(path)
    return paths


class HolderIdentity(Protocol):
    """What the answers need of identity (``IdentityApi`` satisfies it)."""

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]: ...
    async def device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> Device | None: ...


@dataclass(frozen=True, slots=True)
class HolderLookup:
    """Names the holders of conflicting claims for the reader (display names, host, device, session start)."""

    identity: HolderIdentity
    sessions: SessionService

    async def info(self, principal: Principal, claim: Claim) -> HolderInfo:
        holder = claim.holder
        names = await self.identity.members(principal.org_id, [holder.member_id]) if holder.member_id else {}
        summary = names.get(holder.member_id) if holder.member_id else None
        session: Session | None = None
        device_name: str | None = None
        if holder.session_id is not None:
            try:
                session = await self.sessions.visible(principal, holder.session_id)
            except NotFound:
                session = None
            if session is not None and session.device_id is not None:
                device = await self.identity.device(principal.org_id, session.device_id)
                device_name = device.name if device is not None else None
        return HolderInfo(
            member_id=holder.member_id,
            display_name=summary.display_name if summary else "another member",
            your_other_session=holder.member_id is not None and holder.member_id == principal.member_id,
            host_kind=session.host_kind if session else None,
            agent_label="",
            device_name=device_name,
            session_id=holder.session_id,
            session_started_at=session.started_at if session else None,
        )


class HookService:
    def __init__(
        self,
        sessions: SessionService,
        coordination: CoordinationApi,
        journal: Journal,
        holders: HolderLookup,
    ) -> None:
        self._sessions = sessions
        self._coordination = coordination
        self._journal = journal
        self._holders = holders

    async def _record(
        self, session: Session, events: Sequence[DomainEvent], trust: TrustLevel, client: ClientInfo | None = None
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

    async def session_answer(self, session: Session, now: dt.datetime) -> dict[str, Any]:
        return {
            "id": _typeid("ses", session.id),
            "state": session.state.value,
            "lease_end": {"at": format_time(session.lease_end), "seconds_remaining": session.seconds_remaining(now)},
        }

    async def handle(self, principal: Principal, session_id: uuid.UUID, event: Mapping[str, Any]) -> HookAnswer:
        """One canonical hook event of the session (C-BE-12: the session must be the caller's)."""
        name = str(event.get("event", ""))
        session = await self._sessions.own(principal, session_id)
        answer = HookAnswer(coordinated=session.project_id is not None)
        if name == "session.end":
            from baton_server.execution.application.api import EndReason

            ended = await self._sessions.end(principal, session.id, reason=EndReason.HOST_END)
            answer.session = await self.session_answer(ended, ended.ended_at or ended.lease_end)
            return answer
        session = await self._sessions.heartbeat(principal, session.id, activity=True, branch=_branch(event))
        now = session.last_heartbeat_at
        host = event.get("host") or {}
        if host.get("kind") == "unknown" and event.get("unknown_keys"):
            await self._record(
                session,
                [
                    DomainEvent(
                        "hook.unknown_payload",
                        "session",
                        session.id,
                        {
                            "host_kind": "unknown",
                            "event": str(host.get("event_name", name))[:100],
                            "keys": [str(k)[:100] for k in event["unknown_keys"]][:200],
                        },
                    )
                ],
                principal.trust,
            )
        if not answer.coordinated:
            answer.lines.append(UNCOORDINATED)
        elif name == "edit.intent":
            await self._edit_intent(principal, session, event, answer)
        elif name == "edit.done":
            await self._edit_done(principal, session, event, answer)
        elif name == "turn.end" and event.get("usage"):
            usage = event["usage"]
            await self._record(
                session,
                [
                    DomainEvent(
                        "usage.reported",
                        "session",
                        session.id,
                        {
                            "model": _short(usage.get("model")),
                            "input_tokens": _int(usage.get("input_tokens")),
                            "output_tokens": _int(usage.get("output_tokens")),
                        },
                    )
                ],
                principal.trust,
            )
        elif name == "agent.start" and host.get("agent_id"):
            await self._sessions.start_lane(
                principal,
                session.id,
                label=_short(host.get("agent_type")) or "sub-agent",
                agent_type=_short(host.get("agent_type")),
                host_agent_id=str(host["agent_id"])[:200],
            )
        elif name == "agent.stop" and host.get("agent_id"):
            await self._sessions.end_lane_by_host(principal, session, str(host["agent_id"])[:200], LaneOutcome.DONE)
        notices = await self._sessions.take_notices(principal.org_id, session.id)
        answer.notices = [NoticeView(n.kind, n.summary, n.created_at, n.id, n.ref) for n in notices]
        if answer.notices:
            answer.lines.append(notices_line(answer.notices))
        answer.session = await self.session_answer(session, now)
        if session.project_id is not None:
            answer.policy = _policy_subset(await self._coordination.policy_for(principal.org_id, session.project_id))
        return answer

    async def _edit_intent(
        self, principal: Principal, session: Session, event: Mapping[str, Any], answer: HookAnswer
    ) -> None:
        paths = _paths(event)
        if not paths or session.source_id is None or session.project_id is None:
            return
        policy = await self._coordination.policy_for(principal.org_id, session.project_id)
        result = await self._coordination.check(
            principal,
            source_id=session.source_id,
            branch=session.branch,
            paths=paths,
            held_tokens=_held(event.get("held_tokens") or []),
            auto_claim=policy.auto_claim,
        )
        await self._apply_check(principal, session, policy, result, answer, decision_on_conflict=True)

    async def _apply_check(
        self,
        principal: Principal,
        session: Session,
        policy: CoordinationPolicy,
        result: CheckResult,
        answer: HookAnswer,
        *,
        decision_on_conflict: bool,
    ) -> None:
        enforce = policy.enforcement is Enforcement.ENFORCE and session.enforcement_cap != "advise"
        conflicts: list[tuple[str, Claim]] = []
        for path_check in result.paths:
            if path_check.answer is PathAnswer.CONFLICT:
                conflicts.extend((path_check.path, claim) for claim in path_check.claims)
        for claimed in result.claimed:
            claim = claimed.claim
            if (
                claimed.outcome.value in ("granted", "renewed", "covered", "upgraded")
                and claim.fencing_token is not None
            ):
                answer.granted.append(
                    Granted(
                        claim.patterns[0].text if claim.patterns else "",
                        claim.id,
                        claim.fencing_token,
                        claim.mode.value,
                    )
                )
            elif claimed.outcome.value in ("warned", "denied"):
                path = claim.patterns[0].text if claim.patterns else ""
                conflicts.extend((path, other) for other in claimed.conflicts)
        answer.lost = [Lost(lost.claim_id, lost.reason, None, None, None) for lost in result.lost]
        if answer.lost:
            answer.lines.append(lost_line(answer.lost))
        if not conflicts:
            return
        now = result.checked_at or session.last_heartbeat_at
        views = [await self._conflict_view(principal, path, claim, now) for path, claim in _unique(conflicts)]
        answer.conflicts = views
        answer.lines.insert(0, conflict_text(views))
        if decision_on_conflict:
            answer.decision = "deny" if enforce else "warn"
            if enforce:
                events = [
                    DomainEvent(
                        "edit.inside_foreign_claim",
                        "session",
                        session.id,
                        {"path": view.path, "claims": [view.claim_id], "level": "enforce", "decision": "denied"},
                    )
                    for view in views
                ]
                await self._record(session, events, principal.trust)

    async def _conflict_view(self, principal: Principal, path: str, claim: Claim, now: dt.datetime) -> ConflictView:
        """``now`` is the database time of the check: remaining lease time never comes from the process clock."""
        holder = await self._holders.info(principal, claim)
        reason_text: str | None = claim.reason.text if claim.reason is not None else None
        return ConflictView(
            claim_id=claim.id,
            path=path,
            holder=holder,
            mode=claim.mode.value,
            patterns=tuple(pattern.text for pattern in claim.patterns),
            granted_at=claim.granted_at,
            lease_end=claim.effective_end(),
            seconds_remaining=claim.seconds_remaining(now) if claim.effective_end() else 0,
            queue_length=0,
            reason=reason_text,
            reason_author=holder.display_name if reason_text else None,
            position_if_waiting=1,
        )

    async def _edit_done(
        self, principal: Principal, session: Session, event: Mapping[str, Any], answer: HookAnswer
    ) -> None:
        """``tool.recorded`` with paths, git blob hashes, outcome and duration, never contents (R9.7); moves inside
        the holder's own claim extend it (P11)."""
        if session.source_id is None:
            return
        paths = _paths(event)
        done = event.get("done") or {}
        moves = [
            (str(m.get("from", "")), str(m.get("to", "")))
            for m in (done.get("moves") or [])
            if m.get("from") and m.get("to")
        ]
        for moved_from, moved_to in moves:
            validate_wire_path(moved_from)
            validate_wire_path(moved_to)
        hashes = done.get("content_hashes") or {}
        policy = await self._coordination.policy_for(principal.org_id, session.project_id)
        mentions = tuple(
            PathMention(
                session.source_id, path, "/".join(path_key(path, case_sensitive=policy.case_sensitive)), "edited"
            )
            for path in paths
        )
        tool = event.get("tool") or {}
        recorded = DomainEvent(
            "tool.recorded",
            "session",
            session.id,
            {
                "tool": _short(tool.get("name")) or "unknown",
                "paths": paths,
                "content_hashes": [str(hashes[path]) for path in paths if isinstance(hashes.get(path), str)],
                "outcome": "error" if done.get("outcome") == "error" else "ok",
                "duration_ms": _int(done.get("duration_ms")) or 0,
                "tool_use_id": _short((event.get("host") or {}).get("tool_use_id")),
                "moves": [{"from": a, "to": b} for a, b in moves],
                "branch": session.branch,
            },
            paths=mentions,
        )
        client = _client(event)
        await self._record(session, [recorded], principal.trust, client)
        if moves:
            await self._coordination.extend_by_move(principal, source_id=session.source_id, moves=moves)

    # -- git hooks
    async def git_event(self, principal: Principal, event: Mapping[str, Any], session: Session | None) -> HookAnswer:
        """``commit.intent`` and ``push.intent``: the paths against others' claims (R13.3); the caller's own claims
        count only through its own session (C-BE-13)."""
        name = str(event.get("event", ""))
        answer = HookAnswer(coordinated=session is not None and session.project_id is not None)
        if session is None or session.source_id is None or session.project_id is None:
            answer.lines.append(UNCOORDINATED)
            return answer
        if name not in ("commit.intent", "push.intent"):
            return answer
        policy = await self._coordination.policy_for(principal.org_id, session.project_id)
        result = await self._coordination.check(
            principal,
            source_id=session.source_id,
            branch=_branch(event) or session.branch,
            paths=_paths(event),
            held_tokens=_held(event.get("held_tokens") or []),
        )
        await self._apply_check(principal, session, policy, result, answer, decision_on_conflict=True)
        return answer

    # -- outage replay
    async def replay(
        self, principal: Principal, session: Session, events: Sequence[Mapping[str, Any]], *, outage_from: dt.datetime
    ) -> int:
        """P15: replayed edits are recorded with trust ``replayed`` and their client sequence and never call a claim
        procedure; paths inside claims of others granted after the session's last contact become
        ``conflict.after_outage`` with a notice to the holder (R8.11, R8.12, C-BE-14)."""
        if len(events) > MAX_REPLAY_EVENTS:
            raise ValidationFailed("At most 500 events per replay call.", errors=[("/sessions", "too many events")])
        if session.device_id != principal.device_id:
            raise Forbidden("A replay comes from the session's own device.")
        recorded = 0
        for event in events:
            if event.get("event") != "edit.done":
                continue
            paths = _paths(event)
            client = _client(event, outage=True)
            payload = {
                "tool": _short((event.get("tool") or {}).get("name")) or "unknown",
                "paths": paths,
                "content_hashes": [],
                "outcome": "error" if (event.get("done") or {}).get("outcome") == "error" else "ok",
                "duration_ms": _int((event.get("done") or {}).get("duration_ms")) or 0,
                "tool_use_id": None,
                "moves": [],
                "branch": session.branch,
            }
            await self._record(
                session, [DomainEvent("tool.recorded", "session", session.id, payload)], TrustLevel.REPLAYED, client
            )
            recorded += 1
            if session.source_id is None or not paths:
                continue
            result = await self._coordination.check(
                principal, source_id=session.source_id, branch=session.branch, paths=paths
            )
            for path_check in result.paths:
                for claim in path_check.claims if path_check.answer is PathAnswer.CONFLICT else ():
                    if claim.granted_at is not None and claim.granted_at > outage_from:
                        await self._record(
                            session,
                            [
                                DomainEvent(
                                    "conflict.after_outage",
                                    "session",
                                    session.id,
                                    {
                                        "path": path_check.path,
                                        "claims": [claim.id],
                                        "outage_from": outage_from,
                                        "outage_to": session.last_heartbeat_at,
                                    },
                                )
                            ],
                            TrustLevel.REPLAYED,
                        )
                        if claim.holder.session_id is not None:
                            await self._sessions.add_notice(
                                principal.org_id,
                                claim.holder.session_id,
                                "conflict_after_outage",
                                "baton: a session edited inside your claim while it was offline",
                                _typeid("clm", claim.id),
                            )
        return recorded


def _unique(conflicts: Sequence[tuple[str, Claim]]) -> list[tuple[str, Claim]]:
    seen: set[uuid.UUID] = set()
    unique: list[tuple[str, Claim]] = []
    for path, claim in conflicts:
        if claim.id not in seen:
            seen.add(claim.id)
            unique.append((path, claim))
    return unique


def _branch(event: Mapping[str, Any]) -> str | None:
    repo = event.get("repo") or {}
    branch = repo.get("branch")
    return str(branch)[:255] if isinstance(branch, str) and branch else None


def _short(value: object, limit: int = 120) -> str | None:
    return str(value)[:limit] if isinstance(value, str) and value else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**53 else None


def _client(event: Mapping[str, Any], *, outage: bool = False) -> ClientInfo:
    client = event.get("client") or {}
    seq = _int(client.get("seq"))
    when: dt.datetime | None = None
    raw = client.get("time")
    if isinstance(raw, str):
        try:
            when = parse_time(raw)
        except ValueError:
            when = None
    return ClientInfo(seq=seq, time=when, outage=outage)


def _typeid(prefix: str, value: uuid.UUID) -> str:
    from baton_protocol.ids import encode

    return encode(prefix, value)


def _policy_subset(policy: CoordinationPolicy) -> dict[str, Any]:
    """The project's effective policy subset the CLI caches for fail-closed decisions and local filters."""
    return {
        "version": policy.policy_version,
        "enforcement": policy.enforcement.value,
        "fail": "closed" if policy.fail_closed else "open",
        "auto_claim": policy.auto_claim,
        "auto_mode": policy.auto_mode.value,
        "kinds_needing_claims": list(policy.kinds_needing_claims),
        "exempt_paths": list(policy.exempt_paths),
        "shared_paths": list(policy.shared_paths),
        "path_case": "sensitive" if policy.case_sensitive else "insensitive",
        "cache_ttl_seconds": 300,
    }


BRIEFING_FOOTER = SHELL_NOTE
