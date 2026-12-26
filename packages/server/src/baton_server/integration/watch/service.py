"""``postWatchEvents`` (ADR 0039 decision 4, R47.2, R47.3): what ``baton watch`` saw in a member's mapped folder
sources, recorded once per device and client sequence, and the conflicts with other members' claims, answered so
the companion notifies within 10 seconds of the save.

The holder of a claim is told once per claim and observing member while that member keeps saving inside it: the
journal's ``claim.conflict_observed`` entries of the member on the claim are the record, so the rule holds across
calls, restarts and replicas with no table of its own. A holder is told again once 10 minutes pass without one.

The caller's handler holds the unit of work. Nothing here claims, blocks or reverts: an observation never grants or
denies (D76, the ADR's threats). Refusals, before anything is recorded: a token that is not a device token (403), a
source that is not a folder (422), a project the member cannot see (404), a viewer (403), an archived project
(403), and an observation the contract's rules refuse (422).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from pyfly.container import service

from baton_protocol.paths import path_key
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import VIEWER_REFUSAL
from baton_server.integration.watch.observations import (
    Observation,
    conflict_payload,
    document_uri,
    holder_notice,
    notification,
    observation,
    observed_payload,
)
from baton_server.integration.watch.ports import (
    DeviceSessions,
    EditCheck,
    EditConflicts,
    HeldBy,
    HolderNotices,
    WatchedFolder,
    WatchedSources,
    WatchSequences,
)
from baton_server.journal.application.api import ClientInfo, EntryQuery, Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, PathMention
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.shared.kernel.text import sanitize_inline

DEVICE_TOKEN = "device"  # noqa: S105 - a token kind, not a secret
FOLDER = "folder"
CONFLICT_OBSERVED = "claim.conflict_observed"
QUIET_BEFORE_TELLING = dt.timedelta(minutes=10)
"""How long an observing member's saves inside a claim stop before its holder is told again (the client's own limit
for the same warning)."""


@dataclass(slots=True)
class WatchOutcome:
    """The contract's ``WatchResult``."""

    accepted: int = 0
    duplicates: int = 0
    conflicts: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    ignored: list[int] = field(default_factory=list[int])

    def wire(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "conflicts": self.conflicts,
            "ignored": self.ignored,
        }


@dataclass(frozen=True, slots=True)
class _Placed:
    """An observation with the project its path belongs to."""

    seen: Observation
    folder: WatchedFolder


@dataclass(slots=True)
class _Told:
    """Per holder and claim, the paths the call's saves touched inside it: told once when the call ends (as D331
    does for replays), so a burst of saves never floods the holder."""

    project_id: uuid.UUID | None
    session_id: uuid.UUID | None
    tell: bool
    """False when the observing member's earlier saves inside the claim were seen in the last 10 minutes."""
    paths: list[str] = field(default_factory=list[str])


@service
class WatchService:
    def __init__(
        self,
        sequences: WatchSequences,
        sources: WatchedSources,
        conflicts: EditConflicts,
        sessions: DeviceSessions,
        notices: HolderNotices,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._sequences = sequences
        self._sources = sources
        self._conflicts = conflicts
        self._sessions = sessions
        self._notices = notices
        self._journal = journal
        self._clock = clock

    async def observe(self, principal: Principal, batch: Mapping[str, Any]) -> WatchOutcome:
        device_id = _device_of(principal)
        observations = [observation(index, body) for index, body in enumerate(batch.get("observations") or [])]
        placed = await self._placed(principal, observations)
        outcome = WatchOutcome()
        fresh: list[_Placed] = []
        for item in placed:
            if await self._sequences.seen(principal.org_id, device_id, item.seen.client_seq):
                fresh.append(item)
            else:
                outcome.duplicates += 1
        told: dict[tuple[uuid.UUID, uuid.UUID], _Told] = {}
        for (source_id, project_id), group in _groups(fresh).items():
            await self._record_group(principal, device_id, source_id, project_id, group, outcome, told)
        await self._tell(principal, told)
        return outcome

    async def _placed(self, principal: Principal, observations: Sequence[Observation]) -> list[_Placed]:
        """Every observation's project, checked before anything is recorded: a folder source of a project the
        member contributes to; one binding read per source and path."""
        roles = await self._sources.roles(principal)
        folders: dict[tuple[uuid.UUID, str], WatchedFolder] = {}
        placed: list[_Placed] = []
        for seen in observations:
            key = (seen.source_id, seen.path)
            if key not in folders:
                folders[key] = await self._folder(principal, roles, seen)
            placed.append(_Placed(seen, folders[key]))
        return placed

    async def _folder(
        self, principal: Principal, roles: Mapping[uuid.UUID, ProjectRole], seen: Observation
    ) -> WatchedFolder:
        folder = await self._sources.folder_of(principal.org_id, seen.source_id, seen.path)
        role = roles.get(folder.project_id) if folder is not None else None
        if folder is None or role is None or not principal.can_see_project(folder.project_id):
            raise NotFound("source")
        if folder.source_kind != FOLDER:
            raise ValidationFailed(
                "baton watch reports folder sources; the hooks cover a git working tree.",
                errors=[(f"/observations/{seen.index}/source", f"a {folder.source_kind} source")],
            )
        if role is ProjectRole.VIEWER:
            raise Forbidden(VIEWER_REFUSAL)
        if folder.archived:
            # An archived project is read-only (R21.5), and the refusal names it, as a refused claim there does.
            project = sanitize_inline(folder.project_name, 80) if folder.project_name else "The project"
            raise Forbidden(
                f"{project} is archived: baton watch records no saves there.", slug=ProblemType.ARCHIVED_PROJECT
            )
        return folder

    async def _record_group(
        self,
        principal: Principal,
        device_id: uuid.UUID,
        source_id: uuid.UUID,
        project_id: uuid.UUID,
        group: Sequence[_Placed],
        outcome: WatchOutcome,
        told: dict[tuple[uuid.UUID, uuid.UUID], _Told],
    ) -> None:
        folder = group[0].folder
        edits = list(dict.fromkeys(item.seen.path for item in group if item.seen.is_edit))
        every = list(dict.fromkeys(item.seen.path for item in group))
        documents = {path: document_uri(folder.base_uri, path) for path in edits} if folder.base_uri else {}
        checks = await self._conflicts.check(
            principal, source_id=source_id, project_id=project_id, paths=every, documents=documents
        )
        by_path: dict[str, EditCheck] = {check.path: check for check in checks}
        case_sensitive = await self._sources.case_sensitive(principal.org_id, project_id)
        for item in group:
            check = by_path.get(item.seen.path, EditCheck(item.seen.path))
            if check.exempt:
                outcome.ignored.append(item.seen.client_seq)
                continue
            seen = await self._attributed(principal, item.seen)
            await self._record_observed(principal, device_id, project_id, seen, case_sensitive)
            outcome.accepted += 1
            if not seen.is_edit:
                continue
            for held in check.held_by:
                key = (held.member_id, held.claim_id) if held.member_id is not None else None
                if key is not None and key not in told:  # read before this call records its first conflict with it
                    told[key] = _Told(held.project_id, held.session_id, await self._quiet(principal, held.claim_id))
                await self._record_conflict(principal, device_id, seen, held)
                outcome.conflicts.append(
                    {
                        "client_seq": seen.client_seq,
                        "path": seen.path,
                        "conflict": dict(held.body),
                        "notification": notification(held.holder_name, str(held.body["mode"]), seen.path),
                    }
                )
                if key is not None and seen.path not in told[key].paths:
                    told[key].paths.append(seen.path)

    async def _quiet(self, principal: Principal, claim_id: uuid.UUID) -> bool:
        """Whether no conflict of the observing member with the claim was recorded in the last 10 minutes, so its
        holder is told (one read on ``journal_entries_subject_ix``)."""
        since = await self._clock.now() - QUIET_BEFORE_TELLING
        query = EntryQuery(
            subject_type="claim",
            subject_id=str(claim_id),
            member_id=principal.member_id,
            type_prefixes=(CONFLICT_OBSERVED,),
            since=since,
        )
        page = await self._journal.entries(principal.org_id, query, PageRequest(limit=1))
        return not any(entry.type == CONFLICT_OBSERVED and entry.recorded_at >= since for entry in page.items)

    async def _attributed(self, principal: Principal, seen: Observation) -> Observation:
        if seen.session_id is None:
            return seen
        return seen.attributed(await self._sessions.live_on_device(principal, seen.session_id))

    async def _record_observed(
        self,
        principal: Principal,
        device_id: uuid.UUID,
        project_id: uuid.UUID,
        seen: Observation,
        case_sensitive: bool,
    ) -> None:
        entry = EntryDraft(
            "watch.observed",
            "source",
            seen.source_id,
            observed_payload(seen, device_id),
            paths=_mentions(seen, case_sensitive),
        )
        await self._journal.record(
            principal.org_id,
            ChainRef.project(project_id),
            [entry],
            self._attribution(principal, seen),
            project_id=project_id,
            client=ClientInfo(seen.client_seq, seen.client_time, seen.outage),
        )

    async def _record_conflict(
        self, principal: Principal, device_id: uuid.UUID, seen: Observation, held: HeldBy
    ) -> None:
        member = principal.member_id
        if member is None:  # a device token always names its member; refused earlier otherwise
            return
        entry = EntryDraft(CONFLICT_OBSERVED, "claim", held.claim_id, conflict_payload(seen, device_id, member))
        chain = ChainRef.project(held.project_id) if held.project_id else ChainRef.organization(principal.org_id)
        await self._journal.record(
            principal.org_id,
            chain,
            [entry],
            self._attribution(principal, seen),
            project_id=held.project_id,
            client=ClientInfo(seen.client_seq, seen.client_time, seen.outage),
        )

    @staticmethod
    def _attribution(principal: Principal, seen: Observation) -> Attribution:
        """The device's member and device, trust ``device_watch``; a session only when the signal's evidence named a
        live session of the member on this device (D76)."""
        attribution = principal.attribution().with_trust(TrustLevel.DEVICE_WATCH)
        return replace(attribution, session_id=seen.session_id) if seen.session_id is not None else attribution

    async def _tell(self, principal: Principal, told: Mapping[tuple[uuid.UUID, uuid.UUID], _Told]) -> None:
        """The holder at their next call (the holder session's notice) and in their inbox, once per claim, unless
        the observing member's saves inside it were seen in the 10 minutes before the call."""
        telling = {key: entry for key, entry in told.items() if entry.tell}
        if not telling:
            return
        observer = await self._sessions.observer_name(principal)
        for (member_id, claim_id), entry in telling.items():
            listed = entry.paths[0] if len(entry.paths) == 1 else f"{entry.paths[0]} and {len(entry.paths) - 1} more"
            summary = holder_notice(observer, listed)
            observer_id = principal.member_id
            if entry.session_id is not None and observer_id is not None:
                await self._notices.tell_session(
                    principal.org_id, entry.session_id, claim_id=claim_id, observer_id=observer_id, listed=listed
                )
            await self._notices.tell_member(
                principal.org_id, member_id, claim_id=claim_id, project_id=entry.project_id, summary=summary
            )


def _device_of(principal: Principal) -> uuid.UUID:
    """The device token only (the ADR's threats): no session, connector or console caller reports a watch."""
    if principal.token_kind != DEVICE_TOKEN or principal.device_id is None or principal.member_id is None:
        raise Forbidden("baton watch reports with the device's token.")
    return principal.device_id


def _groups(items: Sequence[_Placed]) -> dict[tuple[uuid.UUID, uuid.UUID], list[_Placed]]:
    """The observations per source and project, in their order: one coordination check per group."""
    groups: dict[tuple[uuid.UUID, uuid.UUID], list[_Placed]] = {}
    for item in items:
        groups.setdefault((item.seen.source_id, item.folder.project_id), []).append(item)
    return groups


def _mentions(seen: Observation, case_sensitive: bool) -> tuple[PathMention, ...]:
    """The observation's paths as the journal's path index keeps them (``listJournalEntries`` by path)."""

    def mention(path: str, role: str) -> PathMention:
        return PathMention(seen.source_id, path, "/".join(path_key(path, case_sensitive=case_sensitive)), role)

    if seen.event == "renamed" and seen.from_path is not None:
        return (mention(seen.from_path, "moved_from"), mention(seen.path, "moved_to"))
    return (mention(seen.path, "edited"),)
