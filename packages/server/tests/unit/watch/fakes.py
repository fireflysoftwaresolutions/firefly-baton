"""The watch's ports in memory, with the journal's real rules on the in-memory journal store, for the service's
unit tests and the operation's web tests."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from baton_protocol.ids import encode
from baton_server.integration.watch.ports import EditCheck, HeldBy, WatchedFolder
from baton_server.journal.application.api import Journal
from baton_server.journal.domain.entries import Entry
from baton_server.shared.kernel.principal import Principal, ProjectRole
from packages.server.tests.unit.execution.slices import ORG, device, member
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

FOLDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f01d")
GIT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000617d")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0a7")
OTHER_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0a8")
CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c1a1")
SECOND_CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c1a2")
ANA_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a5e5")
BEN_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b5e5")
LIBRARY = "https://acme.sharepoint.com/sites/mkt/Shared%20Documents/"
ANA, BEN = member("ana"), member("ben")


def conflict_body(claim_id: uuid.UUID = CLAIM, *, mode: str = "exclusive", pattern: str = "pricing/eu.xlsx") -> dict:
    """A ``Conflict`` the contract accepts: Ana's claim, held by her Claude Code session on ana-mbp."""
    return {
        "claim": encode("clm", claim_id),
        "holder": {
            "member": {"id": encode("mbr", ANA), "display_name": "Ana Ruiz"},
            "your_other_session": False,
            "device": {"id": encode("dev", device("ana")), "name": "ana-mbp", "kind": "local"},
        },
        "mode": mode,
        "patterns": [pattern],
        "reason": None,
        "granted_at": "2026-12-22T09:30:00.000000Z",
        "lease_end": {"at": "2026-12-22T10:30:00.000000Z", "seconds_remaining": 1800},
        "lease_class": "session",
        "queue_length": 0,
    }


def held_by_ana(claim_id: uuid.UUID = CLAIM, *, name: str = "Ana Ruiz", mode: str = "exclusive") -> HeldBy:
    return HeldBy(claim_id, PROJECT, ANA, ANA_SESSION, name, conflict_body(claim_id, mode=mode))


class MemorySequences:
    def __init__(self) -> None:
        self.rows: set[tuple[uuid.UUID, uuid.UUID, int]] = set()

    async def seen(self, org_id: uuid.UUID, device_id: uuid.UUID, client_seq: int) -> bool:
        key = (org_id, device_id, client_seq)
        if key in self.rows:
            return False
        self.rows.add(key)
        return True


@dataclass
class Sources:
    folders: dict[uuid.UUID, WatchedFolder] = field(
        default_factory=lambda: {
            FOLDER: WatchedFolder(PROJECT, "folder", archived=False),
            GIT: WatchedFolder(PROJECT, "git", archived=False),
        }
    )
    role_of: dict[uuid.UUID, ProjectRole] = field(default_factory=lambda: {PROJECT: ProjectRole.CONTRIBUTOR})
    reads: int = 0

    async def folder_of(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> WatchedFolder | None:
        self.reads += 1
        return self.folders.get(source_id)

    async def roles(self, principal: Principal) -> Mapping[uuid.UUID, ProjectRole]:
        return self.role_of

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return False


@dataclass
class Conflicts:
    """Claims in the way per path, as coordination would answer them; records each check it was asked."""

    held: dict[str, tuple[HeldBy, ...]] = field(default_factory=dict[str, tuple[HeldBy, ...]])
    exempt: set[str] = field(default_factory=set[str])
    asked: list[tuple[uuid.UUID, tuple[str, ...], dict[str, str]]] = field(
        default_factory=list[tuple[uuid.UUID, tuple[str, ...], dict[str, str]]]
    )

    async def check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID,
        project_id: uuid.UUID,
        paths: Sequence[str],
        documents: Mapping[str, str],
    ) -> list[EditCheck]:
        self.asked.append((source_id, tuple(paths), dict(documents)))
        return [
            EditCheck(path, path in self.exempt, () if path in self.exempt else self.held.get(path, ()))
            for path in paths
        ]


@dataclass
class Sessions:
    live: set[uuid.UUID] = field(default_factory=set[uuid.UUID])

    async def live_on_device(self, principal: Principal, session_id: uuid.UUID) -> bool:
        return session_id in self.live

    async def observer_name(self, principal: Principal) -> str:
        return "Ben Ito"


@dataclass
class Notices:
    sessions: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]] = field(
        default_factory=list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]]
    )
    members: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, str]] = field(
        default_factory=list[tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, str]]
    )

    async def tell_session(
        self, org_id: uuid.UUID, session_id: uuid.UUID, *, claim_id: uuid.UUID, observer_id: uuid.UUID, listed: str
    ) -> None:
        self.sessions.append((session_id, claim_id, observer_id, listed))

    async def tell_member(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        self.members.append((member_id, claim_id, project_id, summary))


@dataclass
class World:
    sequences: MemorySequences = field(default_factory=MemorySequences)
    sources: Sources = field(default_factory=Sources)
    conflicts: Conflicts = field(default_factory=Conflicts)
    sessions: Sessions = field(default_factory=Sessions)
    notices: Notices = field(default_factory=Notices)
    store: MemoryJournal = field(default_factory=MemoryJournal)
    clock: FixedClock = field(default_factory=FixedClock)

    def __post_init__(self) -> None:
        self.journal = Journal(self.store, self.clock, reader=self.store, texts=self.store, text_writer=self.store)

    def entries(self) -> list[Entry]:
        return [entry for entries in self.store.entries_by_chain.values() for entry in entries]

    def types(self) -> list[str]:
        return [entry.type for entry in self.entries()]


def observation(seq: int, path: str = "pricing/eu.xlsx", **changes: Any) -> dict[str, Any]:
    return {
        "client_seq": seq,
        "source": encode("src", FOLDER),
        "event": "saved",
        "path": path,
        "content_hash": "3b18e512dba79e4c8300dd08aeb37f8e728b8dad",
        "size": 48_213,
        "signal": "unattributed",
        **changes,
    }


ORGANIZATION = ORG
