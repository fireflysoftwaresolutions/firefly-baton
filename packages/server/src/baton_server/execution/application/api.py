"""The execution context's published interface and its reactions to identity and coordination facts."""

from __future__ import annotations

from baton_server.coordination.domain.events import HolderNotice
from baton_server.execution.application.ports import SessionFilter, SessionProject
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import SessionService, SessionStartRequest, StartedSession
from baton_server.execution.domain.sessions import (
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    Session,
    SessionState,
    StatusBlock,
)
from baton_server.execution.domain.work import Activity, Decision, Notice, ProgressRun, RunMessage, RunMode, Step
from baton_server.identity.domain.events import (
    DeviceCompromised,
    DeviceRevoked,
    MemberDeactivated,
    SessionTokensRevoked,
)
from baton_server.shared.kernel.facts import FactBus

__all__ = [
    "Activity",
    "Decision",
    "EndReason",
    "Lane",
    "LaneOutcome",
    "Liveness",
    "Notice",
    "ProgressRun",
    "RunMessage",
    "RunMode",
    "RunService",
    "Session",
    "SessionFilter",
    "SessionProject",
    "SessionService",
    "SessionStartRequest",
    "SessionState",
    "StartedSession",
    "StatusBlock",
    "Step",
    "subscribe",
]

_NOTICE_TEXT = {
    "granted_from_queue": ("granted_from_queue", "baton: your waiting claim was granted from the queue"),
    "expired": ("claim_lost", "baton: one of your claims expired"),
    "broken": ("broken", "baton: a maintainer broke one of your claims"),
}


def subscribe(facts: FactBus, sessions: SessionService) -> None:
    """Wire execution's reactions, run inside the transaction that raised each fact."""

    async def on_holder_notice(fact: HolderNotice) -> None:
        kind_text = _NOTICE_TEXT.get(fact.kind)
        if kind_text is None or fact.session_id is None:
            return
        from baton_protocol.ids import encode

        await sessions.add_notice(
            fact.org_id, fact.session_id, kind_text[0], kind_text[1], encode("clm", fact.claim_id)
        )

    async def on_device_revoked(fact: DeviceRevoked) -> None:
        ids = await sessions.live_of_device(fact.org_id, fact.device_id)
        await sessions.end_sessions(fact.org_id, ids, EndReason.DEVICE_LOST if fact.lost else EndReason.TOKEN_REVOKED)

    async def on_device_compromised(fact: DeviceCompromised) -> None:
        ids = await sessions.live_of_device(fact.org_id, fact.device_id)
        await sessions.end_sessions(fact.org_id, ids, EndReason.TOKEN_REVOKED)

    async def on_tokens_revoked(fact: SessionTokensRevoked) -> None:
        await sessions.end_sessions(fact.org_id, fact.session_ids, EndReason.TOKEN_REVOKED)

    async def on_member_deactivated(fact: MemberDeactivated) -> None:
        ids = await sessions.live_of_member(fact.org_id, fact.member_id)
        await sessions.end_sessions(fact.org_id, ids, EndReason.MEMBER_REMOVED)

    facts.subscribe(HolderNotice, on_holder_notice)
    facts.subscribe(DeviceRevoked, on_device_revoked)
    facts.subscribe(DeviceCompromised, on_device_compromised)
    facts.subscribe(SessionTokensRevoked, on_tokens_revoked)
    facts.subscribe(MemberDeactivated, on_member_deactivated)
