"""Ports of the privacy context: its repository and what it reads and changes in other contexts.

Every method runs in the caller's unit of work. ``DataRequestRepository`` is the one writer of ``data_requests``;
``PersonalDataSource`` is one category of the export (one bean per category of the processing notice, so an owning
context can later answer its own category through its published interface); ``ErasureSweep`` removes what an
erasure leaves outside identity and the journal; ``People`` and ``Notices`` are identity and the inbox, bound in
``bindings.py``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

from baton_server.privacy.domain.requests import DataRequest, RequestKind
from baton_server.shared.kernel.pagination import Page, PageRequest

type Record = dict[str, Any]


class DataRequestRepository(Protocol):
    async def add(self, request: DataRequest) -> None:
        """Insert the row; a second open request of the member and kind raises ``TransitionNotAllowed``."""
        ...

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID) -> DataRequest | None: ...

    async def lock(self, org_id: uuid.UUID, request_id: uuid.UUID, *, skip_locked: bool = False) -> DataRequest | None:
        """The request with its row ``FOR UPDATE`` (``SKIP LOCKED`` for the job: None while another unit holds it)."""
        ...

    async def save(self, request: DataRequest) -> None:
        """Write the mutable columns: state, approver, completion, reference digest, window, download, refusal,
        tries and lease."""
        ...

    async def open_of(self, org_id: uuid.UUID, member_id: uuid.UUID, kind: RequestKind) -> DataRequest | None:
        """The member's open request of ``kind`` (requested, approved or running), if any."""
        ...

    async def list(self, org_id: uuid.UUID, member_id: uuid.UUID | None, page: PageRequest) -> Page[DataRequest]:
        """Newest first, then id (``x-baton-sort``); one member's when ``member_id`` is set."""
        ...

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Requested exports no lease holds at ``now``, approved erasures and exports whose window ended by ``now``,
        oldest first; no lock."""
        ...

    async def put_artifact(self, org_id: uuid.UUID, request_id: uuid.UUID, content: bytes) -> None: ...

    async def take_artifact(self, org_id: uuid.UUID, request_id: uuid.UUID) -> bytes | None:
        """The stored artifact, deleted in the same statement; None when there is none."""
        ...

    async def drop_artifacts_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Delete every stored artifact of the member's exports (an erasure); answers how many."""
        ...

    async def delete_finished_before(self, org_id: uuid.UUID, cutoff: dt.datetime) -> int:
        """Delete completed requests that ended, and refused or failed ones asked for, before ``cutoff``."""
        ...


class PersonalDataSource(Protocol):
    """One category of the export (``processing.CATEGORIES``): the records about this member only, JSON-ready (ids,
    times and texts), tokens and cookies as metadata without hashes."""

    category: ClassVar[str]

    async def records(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Record]: ...


class MemberProfiles(Protocol):
    async def profile(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Record | None:
        """The member as the contract's ``Member`` (with their teams), None for an unknown member."""
        ...

    async def host_kinds(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[str]:
        """The agent host kinds the member used (``agents.host_kind``)."""
        ...


class ExportReads(Protocol):
    async def lift_timeouts(self) -> None:
        """In the export's own read-only snapshot, before it reads a member's data: raise that unit's statement and
        transaction timeouts above ``baton_app``'s defaults, for that unit only (``transaction_timeout`` to ``'0'``
        first, then to the export's limit, since PostgreSQL 17 keeps a running timer's deadline when the value is only
        raised)."""
        ...


@dataclass(frozen=True, slots=True)
class Swept:
    search_documents: int
    idempotency_keys: int
    imports: int
    texts: int
    """The texts other people wrote on records about the member that the sweep erased."""
    summaries: int = 0
    """The inbox summaries, of any member, in which baton had worded the member's name."""


class ErasureSweep(Protocol):
    async def names(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        """Every name the member had, now and in each earlier version of her record, read before identity replaces
        them: baton worded the name of the moment into inbox summaries, and her history keeps each name as long as
        the inbox keeps a summary that words it (both follow the journal's retention)."""
        ...

    async def device_names(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, list[str]]:
        """Every name each of the member's devices had, now and in each earlier version, by device, read before
        identity gives them pseudonyms: a handoff's notice words the name of the moment after hers."""
        ...

    async def merged_identities(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        """The ``user@machine`` identity of each import placeholder merged into the member (R32.3), read before
        identity erases them: an import's report names it."""
        ...

    async def sweep(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        pseudonym: str,
        names: Collection[str] = (),
        devices: Mapping[uuid.UUID, Collection[str]] | None = None,
        merged: Collection[str] = (),
    ) -> Swept:
        """What an erasure removes outside identity and the journal (data-model.md, "Retention, partitions and
        erasure"): the member's search documents, the idempotency rows of their tokens and console sessions, their
        ``user@machine`` identities in import maps and reports, replaced by ``pseudonym``, the texts others wrote on
        her data requests, her notices of them and her project grants (body and salt cleared, D707), and ``names``,
        the member's names as ``names`` read them before identity erased them, wherever baton worded one into an
        inbox summary, replaced by ``pseudonym``; and ``devices``, her devices' names as ``device_names`` read them,
        where a summary words one after her name, each replaced by the pseudonym identity gave that device; and
        ``merged``, the identities of the placeholders merged into her, in every import whose report names one,
        replaced by ``pseudonym`` as her own are."""
        ...


class OrganizationFacts(Protocol):
    @property
    def retention_months(self) -> int: ...
    @property
    def legal_hold(self) -> bool: ...
    @property
    def privacy_notice(self) -> dict[str, str] | None: ...


class MemberFacts(Protocol):
    @property
    def status(self) -> str:
        """``invited``, ``active``, ``deactivated`` or ``erased``."""
        ...

    @property
    def display_name(self) -> str:
        """The name baton shows, and words into some inbox summaries; ``former member <n>`` once erased."""
        ...


class ErasedFacts(Protocol):
    @property
    def pseudonym_no(self) -> int: ...
    @property
    def texts_erased(self) -> int: ...


class People(Protocol):
    """Identity's published interface, as far as data requests use it."""

    async def organization(self, org_id: uuid.UUID) -> OrganizationFacts: ...
    async def organization_ids(self) -> list[uuid.UUID]: ...
    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberFacts]: ...
    async def lock_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> MemberFacts | None:
        """The member, its row locked until the unit ends: identity's reactivation locks it first."""
        ...

    async def erase_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> ErasedFacts: ...
    async def deactivate_after_restore(
        self, org_id: uuid.UUID, member_id: uuid.UUID, successor_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """A deactivation a restore lost, applied again by the system; answers the successor the work went to, or
        None when the restored database holds no such active person."""
        ...

    async def active_admin_ids(self, org_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def is_person(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """Whether the member is a person of the organization (a placeholder is not, nor an agent or a service
        account, which are no members), whatever their status."""
        ...


class Notices(Protocol):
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
        """One inbox notice about a data request for its member."""
        ...

    async def tell_admins(
        self, org_id: uuid.UUID, admin_ids: Collection[uuid.UUID], member_id: uuid.UUID, summary: str
    ) -> None:
        """One inbox notice about a member for each of ``admin_ids``."""
        ...

    async def tell_admins_of_request(
        self, org_id: uuid.UUID, admin_ids: Collection[uuid.UUID], request_id: uuid.UUID, summary: str
    ) -> None:
        """One inbox notice about a data request for each of ``admin_ids``."""
        ...


type Sources = Sequence[PersonalDataSource]
