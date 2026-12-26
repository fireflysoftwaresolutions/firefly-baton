"""In-memory ports of the privacy context, with the rules of their PostgreSQL adapters: one open request of each
kind per member, newest-first pages, row locks a test can hold, and the artifact kept beside the row."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.privacy.application.ports import PersonalDataSource, Record, Swept
from baton_server.privacy.domain.processing import CATEGORIES
from baton_server.privacy.domain.requests import MACHINE, DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, TransitionNotAllowed
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


def member(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"member:{name}")


def person(
    name: str, *, role: OrgRole = OrgRole.MEMBER, token_kind: str | None = None, stepped_up: dt.datetime | None = None
) -> Principal:
    """A person in the console (``token_kind`` None), or behind a token of that kind."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.ADMIN}) if role is OrgRole.ADMIN else frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE if token_kind is None else TrustLevel.DEVICE_HOOK,
        surface=Surface.CONSOLE if token_kind is None else Surface.LOCAL,
        member_id=member(name),
        console_session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"console:{name}") if token_kind is None else None,
        token_kind=token_kind,
        org_role=role,
        step_up_until=stepped_up,
    )


def _finished_before(row: DataRequest, cutoff: dt.datetime) -> bool:
    """The retention query's rule: a completed request that ended before ``cutoff``, or a refused or failed one asked
    for before it."""
    if row.state is RequestState.COMPLETED:
        return row.completed_at is not None and row.completed_at < cutoff
    return row.state in (RequestState.REFUSED, RequestState.FAILED) and row.created_at < cutoff


class MemoryRequests:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, DataRequest] = {}
        self.artifacts: dict[uuid.UUID, bytes] = {}
        self.held: set[uuid.UUID] = set()
        """Rows another unit holds: a ``SKIP LOCKED`` read passes them."""

    async def add(self, request: DataRequest) -> None:
        if any(
            row.org_id == request.org_id
            and row.member_id == request.member_id
            and row.kind is request.kind
            and row.state.open
            for row in self.rows.values()
        ):
            raise TransitionNotAllowed(MACHINE, RequestState.REQUESTED.value, "ask", ())
        self.rows[request.id] = dataclasses.replace(request)

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID) -> DataRequest | None:
        row = self.rows.get(request_id)
        return dataclasses.replace(row) if row is not None and row.org_id == org_id else None

    async def lock(self, org_id: uuid.UUID, request_id: uuid.UUID, *, skip_locked: bool = False) -> DataRequest | None:
        if skip_locked and request_id in self.held:
            return None
        return await self.get(org_id, request_id)

    async def save(self, request: DataRequest) -> None:
        self.rows[request.id] = dataclasses.replace(request)

    async def open_of(self, org_id: uuid.UUID, member_id: uuid.UUID, kind: RequestKind) -> DataRequest | None:
        for row in self.rows.values():
            if row.org_id == org_id and row.member_id == member_id and row.kind is kind and row.state.open:
                return dataclasses.replace(row)
        return None

    async def list(self, org_id: uuid.UUID, member_id: uuid.UUID | None, page: PageRequest) -> Page[DataRequest]:
        rows = sorted(
            (r for r in self.rows.values() if r.org_id == org_id and member_id in (None, r.member_id)),
            key=lambda r: (-r.created_at.timestamp(), str(r.id)),
        )
        start = 0
        if page.after is not None:
            start = next(i for i, r in enumerate(rows) if r.id == page.after.id) + 1
        return page_of(rows[start : start + page.limit + 1], page, lambda r: Cursor(None, r.id))

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> list[uuid.UUID]:
        due = [
            r
            for r in self.rows.values()
            if r.org_id == org_id
            and ((r.due_for_work and not r.held(now)) or (r.download_until is not None and r.download_until <= now))
        ]
        return [r.id for r in sorted(due, key=lambda r: (r.created_at, r.id))][:limit]

    async def put_artifact(self, org_id: uuid.UUID, request_id: uuid.UUID, content: bytes) -> None:
        self.artifacts[request_id] = content

    async def take_artifact(self, org_id: uuid.UUID, request_id: uuid.UUID) -> bytes | None:
        return self.artifacts.pop(request_id, None)

    async def drop_artifacts_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        mine = [rid for rid in self.artifacts if self.rows[rid].member_id == member_id]
        for rid in mine:
            del self.artifacts[rid]
            self.rows[rid] = dataclasses.replace(self.rows[rid], artifact_ref_hash=None, download_until=None)
        return len(mine)

    async def delete_finished_before(self, org_id: uuid.UUID, cutoff: dt.datetime) -> int:
        gone = [rid for rid, row in self.rows.items() if row.org_id == org_id and _finished_before(row, cutoff)]
        for rid in gone:
            del self.rows[rid]
        return len(gone)


@dataclass
class Organization:
    retention_months: int = 13
    legal_hold: bool = False
    privacy_notice: dict[str, str] | None = None


@dataclass
class MemberRow:
    status: str = "active"
    kind: str = "person"
    display_name: str = ""


@dataclass
class Erased:
    pseudonym_no: int
    texts_erased: int


@dataclass
class FakePeople:
    organization_row: Organization = field(default_factory=Organization)
    people: dict[uuid.UUID, MemberRow] = field(default_factory=dict[uuid.UUID, MemberRow])
    erased: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    locked: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    """The members whose rows were locked, in order."""
    deactivated: list[tuple[uuid.UUID, uuid.UUID | None]] = field(
        default_factory=list[tuple[uuid.UUID, uuid.UUID | None]]
    )
    """The deactivations applied again after a restore: the member and the successor asked for."""
    admins: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    journal: MemoryJournal | None = None

    async def organization(self, org_id: uuid.UUID) -> Organization:
        return self.organization_row

    async def organization_ids(self) -> list[uuid.UUID]:
        return [ORG]

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, MemberRow]:
        return {m: self.people[m] for m in member_ids if m in self.people}

    async def lock_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> MemberRow | None:
        self.locked.append(member_id)
        return self.people.get(member_id)

    async def deactivate_after_restore(
        self, org_id: uuid.UUID, member_id: uuid.UUID, successor_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """As identity does: the last active admin cannot leave; otherwise the member is deactivated, and the work
        goes to the successor only when it is another active member here."""
        if self.admins == [member_id]:
            raise Forbidden("The last active admin cannot be removed.")
        self.deactivated.append((member_id, successor_id))
        self.people[member_id] = MemberRow("deactivated")
        successor = self.people.get(successor_id) if successor_id is not None else None
        if successor is None or successor.status != "active" or successor_id == member_id:
            return None
        return successor_id

    async def active_admin_ids(self, org_id: uuid.UUID) -> list[uuid.UUID]:
        return list(self.admins)

    async def is_person(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        found = self.people.get(member_id)
        return found is not None and found.kind == "person"

    async def erase_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Erased:
        """As identity does: the member's texts go with it (through the journal's retention gateway)."""
        self.erased.append(member_id)
        self.people[member_id] = MemberRow("erased")
        texts = await self.journal.erase_texts(org_id, member_id) if self.journal is not None else 0
        return Erased(len(self.erased), texts)


@dataclass
class Notice:
    member_id: uuid.UUID
    request_id: uuid.UUID
    summary: str
    reason: str | None
    reason_author_member_id: uuid.UUID | None


class MemoryNotices:
    def __init__(self) -> None:
        self.sent: list[Notice] = []
        self.to_admins: list[tuple[tuple[uuid.UUID, ...], uuid.UUID, str]] = []
        """Each notice about a member to the admins: whom, the member, the summary."""
        self.of_requests: list[tuple[tuple[uuid.UUID, ...], uuid.UUID, str]] = []
        """Each notice about a data request to the admins: whom, the request, the summary."""

    async def tell_admins_of_request(
        self, org_id: uuid.UUID, admin_ids: Collection[uuid.UUID], request_id: uuid.UUID, summary: str
    ) -> None:
        self.of_requests.append((tuple(admin_ids), request_id, summary))

    async def tell_admins(
        self, org_id: uuid.UUID, admin_ids: Collection[uuid.UUID], member_id: uuid.UUID, summary: str
    ) -> None:
        self.to_admins.append((tuple(admin_ids), member_id, summary))

    async def notify(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        request_id: uuid.UUID,
        summary: str,
        *,
        reason: str | None = None,
        reason_author_member_id: uuid.UUID | None = None,
    ) -> None:
        self.sent.append(Notice(member_id, request_id, summary, reason, reason_author_member_id))


class FixedSource:
    """One category's records, as given."""

    def __init__(self, category: str, records: list[Record] | None = None) -> None:
        self.category = category
        self.by_member: dict[uuid.UUID, list[Record]] = {}
        self.default = records or []

    async def records(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Record]:
        return self.by_member.get(member_id, self.default)


def sources() -> dict[str, FixedSource]:
    return {category: FixedSource(category) for category in CATEGORIES}


class FakeProfiles:
    def __init__(self) -> None:
        self.hosts: frozenset[str] = frozenset({"claude-code"})

    async def profile(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Record | None:
        return {
            "id": encode("mbr", member_id),
            "kind": "person",
            "status": "active",
            "org_role": "member",
            "display_name": "Ana",
            "version": 1,
        }

    async def host_kinds(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[str]:
        return self.hosts


class MemorySweep:
    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, str]] = []
        self.had: dict[uuid.UUID, list[str]] = {}
        """Every name each member had, as ``names`` reads it from identity's rows and history."""
        self.given: list[tuple[str, ...]] = []
        """The names each sweep was given to reword in inbox summaries."""

    async def names(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        return list(self.had.get(member_id, []))

    async def device_names(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, list[str]]:
        return {}

    async def merged_identities(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        return []

    async def sweep(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        pseudonym: str,
        names: Collection[str] = (),
        devices: Mapping[uuid.UUID, Collection[str]] | None = None,
        merged: Collection[str] = (),
    ) -> Swept:
        self.calls.append((member_id, pseudonym))
        self.given.append(tuple(names))
        return Swept(2, 1, 0, 3)


class World:
    """The privacy context's use cases on in-memory ports, with Ana (a member), Ben (a member) and Ada (an admin)."""

    def __init__(self) -> None:
        self.clock = FixedClock()
        self.store = MemoryJournal()
        self.journal = Journal(self.store, self.clock, reader=self.store, texts=self.store, text_writer=self.store,
                               retention=self.store)  # fmt: skip
        self.requests = MemoryRequests()
        self.people = FakePeople(journal=self.store)
        for name in ("ana", "ben", "ada"):
            self.people.people[member(name)] = MemberRow()
        self.notices = MemoryNotices()
        self.sources = sources()
        self.profiles = FakeProfiles()
        self.sweep = MemorySweep()

    def source_list(self) -> list[PersonalDataSource]:
        return [cast("PersonalDataSource", source) for source in self.sources.values()]

    def entries(self) -> list[Any]:
        return [entry for chain in self.store.entries_by_chain.values() for entry in chain]

    def types(self) -> list[str]:
        return [entry.type for entry in self.entries()]
