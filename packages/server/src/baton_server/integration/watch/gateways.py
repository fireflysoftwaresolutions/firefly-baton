"""The watch's ports over portfolio, coordination, execution and the inbox (``integration.watch.ports``), through
their published application interfaces only. Each context is resolved lazily, at the first call, as the hooks'
gateways do: several of them read each other at construction."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import Provider, component

from baton_protocol.ids import encode
from baton_server.coordination.application.api import Claim, ClaimSpec, CoordinationApi, Mode, PathAnswer, ResourceKind
from baton_server.execution.application.api import SessionService
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi, InboxKind
from baton_server.integration.watch.ports import (
    DeviceSessions,
    EditCheck,
    EditConflicts,
    HeldBy,
    HolderNotices,
    WatchedFolder,
    WatchedSources,
)
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal, ProjectRole

NOTICE_KIND = "conflict_observed"
"""The holder session's notice (D446)."""


@component
class PortfolioWatchedSources(WatchedSources):
    def __init__(self, portfolio: Provider[PortfolioApi], coordination: Provider[CoordinationApi]) -> None:
        self._portfolio = portfolio
        self._coordination = coordination

    async def folder_of(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> WatchedFolder | None:
        binding = await self._portfolio.get().project_of_path(org_id, source_id, path)
        if binding is None:
            return None
        return WatchedFolder(
            binding.project_id, binding.source_kind, binding.archived, binding.base_uri, binding.project_name
        )

    async def roles(self, principal: Principal) -> Mapping[uuid.UUID, ProjectRole]:
        return await self._portfolio.get().roles(principal)

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return (await self._coordination.get().policy_for(org_id, project_id)).case_sensitive


@component
class CoordinationEditConflicts(EditConflicts):
    """A watched edit as coordination's read-only check: the paths as an exclusive edit, and each synced path's
    document as a resource of the library's scope (R43.5), so a part claim on the document is in the way too."""

    def __init__(self, coordination: Provider[CoordinationApi]) -> None:
        self._coordination = coordination

    async def check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID,
        project_id: uuid.UUID,
        paths: Sequence[str],
        documents: Mapping[str, str],
    ) -> list[EditCheck]:
        api = self._coordination.get()
        synced = [path for path in paths if path in documents]
        resources = [
            ClaimSpec(kind=ResourceKind.DOC, mode=Mode.EXCLUSIVE, doc_uri=documents[path], project_id=project_id)
            for path in synced
        ]
        result = await api.check(
            principal, source_id=source_id, branch=None, paths=paths, mode=Mode.EXCLUSIVE, resources=resources
        )
        by_path, by_document = result.paths[: len(paths)], result.paths[len(paths) :]
        in_the_way: dict[str, list[Claim]] = {path: [] for path in paths}
        exempt: set[str] = set()
        for path, answer in zip(paths, by_path, strict=True):
            if answer.answer is PathAnswer.EXEMPT:
                exempt.add(path)
            elif answer.answer is PathAnswer.CONFLICT:
                in_the_way[path].extend(answer.claims)
        for path, answer in zip(synced, by_document, strict=True):
            if answer.answer is PathAnswer.CONFLICT and path not in exempt:
                in_the_way[path].extend(answer.claims)
        others = {
            path: _others(principal, claims) for path, claims in in_the_way.items() if path not in exempt and claims
        }
        wanted = list(dict.fromkeys(claim.id for claims in others.values() for claim in claims))
        bodies = await api.claim_bodies(principal, wanted) if wanted else {}
        checks: list[EditCheck] = []
        for path in paths:
            held = tuple(_held_by(claim, bodies[claim.id]) for claim in others.get(path, []) if claim.id in bodies)
            checks.append(EditCheck(path, exempt=path in exempt, held_by=held))
        return checks


def _others(principal: Principal, claims: Sequence[Claim]) -> list[Claim]:
    """Another holder's claims, each once: the member's own claims (any of their sessions, a lock of theirs) are the
    editor's, not in their way; a watched save cannot tell which of the member's sessions made it."""
    seen: set[uuid.UUID] = set()
    found: list[Claim] = []
    for claim in claims:
        if claim.id in seen or (claim.holder.member_id is not None and claim.holder.member_id == principal.member_id):
            continue
        if claim.mode not in (Mode.EXCLUSIVE, Mode.SHARED):
            continue
        seen.add(claim.id)
        found.append(claim)
    return found


def _held_by(claim: Claim, body: Mapping[str, Any]) -> HeldBy:
    """The contract's ``Conflict`` of a conflicting claim, from its ``Claim`` body (one batch read of the
    references), and the holder as people name them."""
    holder = dict(body.get("holder") or {})
    conflict = {
        "claim": body["id"],
        "holder": holder,
        "mode": claim.mode.value,
        "patterns": [pattern.text for pattern in claim.patterns] or [claim.resource_key()],
        "reason": body.get("reason"),
        "granted_at": body.get("granted_at") or body.get("requested_at"),
        "lease_end": body["lease_end"],
        "lease_class": body["lease_class"],
        "queue_length": body.get("queue_length") or 0,
    }
    return HeldBy(
        claim_id=claim.id,
        project_id=claim.project_id,
        member_id=claim.holder.member_id,
        session_id=claim.holder.session_id,
        holder_name=_name(holder),
        body=conflict,
    )


def _name(holder: Mapping[str, Any]) -> str:
    member = holder.get("member") or {}
    agent = holder.get("agent") or {}
    return str(member.get("display_name") or agent.get("label") or "another member")


@component
class ExecutionDeviceSessions(DeviceSessions):
    def __init__(self, sessions: Provider[SessionService], identity: Provider[IdentityApi]) -> None:
        self._sessions = sessions
        self._identity = identity

    async def live_on_device(self, principal: Principal, session_id: uuid.UUID) -> bool:
        try:
            session = await self._sessions.get().own(principal, session_id)
        except NotFound:
            return False
        return (
            session.live
            and principal.device_id is not None
            and session.device_id == principal.device_id
            and session.member_id == principal.member_id
        )

    async def observer_name(self, principal: Principal) -> str:
        if principal.member_id is None:
            return "another member"
        found = (await self._identity.get().members(principal.org_id, [principal.member_id])).get(principal.member_id)
        return found.display_name if found is not None else "another member"


@component
class WatchHolderNotices(HolderNotices):
    def __init__(self, sessions: Provider[SessionService], inbox: Provider[InboxApi]) -> None:
        self._sessions = sessions
        self._inbox = inbox

    async def tell_session(
        self, org_id: uuid.UUID, session_id: uuid.UUID, *, claim_id: uuid.UUID, observer_id: uuid.UUID, listed: str
    ) -> None:
        facts = {"observer": str(observer_id), "listed": listed}
        await self._sessions.get().add_notice_facts(org_id, session_id, NOTICE_KIND, facts, encode("clm", claim_id))

    async def tell_member(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        await self._inbox.get().notify(
            org_id,
            member_ids=[member_id],
            kind=InboxKind.NOTICE.value,
            ref_type="claim",
            ref_id=encode("clm", claim_id),
            summary=summary,
            project_id=project_id,
        )
