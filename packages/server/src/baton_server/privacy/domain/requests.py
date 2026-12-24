"""Data requests: a member's export (GDPR article 15 and 20) or erasure (article 17) and its state machine (ADR 0016
decision 7, ADR 0025, D55).

An **export** is due one hour after it is asked for: the job takes it from **requested** through **running** to
**completed**, and from then the member downloads its artifact once, through a one-time link, until
``download_until`` (24 hours after completion). The download clears the reference and the window; a window that
passes without a download expires the same way. The job counts each try when it takes the export (``attempts``)
and holds it with a lease (``lease_end``) that outlasts the read, so no other replica takes it meanwhile and a
replica that dies during the read has counted its try (D661); after the fifth try, failed or never finished, the
export ends **failed**, which is not open, so the member may ask again (D647). An **erasure** is due 30
days after it is asked for: an admin approves it (**approved**) or refuses it with a reason (**refused**); the job
takes an approved one through **running** to **completed**. After a restore, the system approves one whose approval
the restore lost (``approve_after_restore``), with a reason that says why, since no member approves it.

It is a pyfly aggregate root. Every transition that is a fact of the journal's catalog returns its entry draft
(contracts/events.md: ``data_request.created``, ``approved``, ``refused``, ``completed``, ``failed``,
``downloaded``, ``expired``), which names the member by id only. Whatever a caller may not learn about a request
(another member's export, a used or expired link, a wrong reference) answers the same ``NotFound``.
"""

from __future__ import annotations

import datetime as dt
import hmac
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot

from baton_server.shared.kernel.errors import NotFound, TransitionNotAllowed
from baton_server.shared.kernel.events import EntryDraft, TextField

EXPORT_DUE: Final = dt.timedelta(hours=1)
ERASURE_DUE: Final = dt.timedelta(days=30)
DOWNLOAD_WINDOW: Final = dt.timedelta(hours=24)
REASON_MAX: Final = 2_000
MAX_TRIES: Final = 5
"""The tries after which an export that is still not completed ends ``failed`` (D647)."""
EXPORT_SNAPSHOT_LIMIT: Final = dt.timedelta(minutes=10)
"""How long the export's read-only snapshot may run: its ``transaction_timeout``."""
EXPORT_LEASE: Final = EXPORT_SNAPSHOT_LIMIT + dt.timedelta(minutes=1)
"""How long the job's take holds an export: past the snapshot's limit, with the store's 30 seconds and a margin, so
a lease ends only after the replica that holds it has finished or died (D661)."""
MACHINE: Final = "data request"


class RequestKind(StrEnum):
    EXPORT = "export"
    ERASURE = "erasure"


class RequestState(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    RUNNING = "running"
    COMPLETED = "completed"
    REFUSED = "refused"
    FAILED = "failed"

    @property
    def open(self) -> bool:
        """Still to be answered or done: a member has at most one open request of each kind."""
        return self in (RequestState.REQUESTED, RequestState.APPROVED, RequestState.RUNNING)


_ALLOWED: Final[dict[tuple[RequestKind, RequestState], tuple[str, ...]]] = {
    (RequestKind.EXPORT, RequestState.REQUESTED): ("start",),
    (RequestKind.EXPORT, RequestState.RUNNING): ("complete",),
    (RequestKind.EXPORT, RequestState.COMPLETED): (),
    (RequestKind.EXPORT, RequestState.FAILED): (),
    (RequestKind.ERASURE, RequestState.REQUESTED): ("approve", "refuse"),
    (RequestKind.ERASURE, RequestState.APPROVED): ("start",),
    (RequestKind.ERASURE, RequestState.RUNNING): ("complete",),
    (RequestKind.ERASURE, RequestState.COMPLETED): (),
    (RequestKind.ERASURE, RequestState.REFUSED): (),
}


@dataclass(slots=True, eq=False)
class DataRequest(AggregateRoot[uuid.UUID]):
    """``artifact_ref_hash`` is the SHA-256 of the latest one-time download reference (never the reference);
    ``refusal_text_id`` the stored text of an admin's refusal; ``lease_end`` when the hold of the job's last take of
    an export ends, None while no take holds it."""

    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    kind: RequestKind
    member_id: uuid.UUID
    requested_by_member_id: uuid.UUID
    due_at: dt.datetime
    created_at: dt.datetime
    state: RequestState = RequestState.REQUESTED
    approved_by_member_id: uuid.UUID | None = None
    completed_at: dt.datetime | None = None
    artifact_ref_hash: bytes | None = None
    download_until: dt.datetime | None = None
    downloaded_at: dt.datetime | None = None
    refusal_text_id: uuid.UUID | None = None
    attempts: int = 0
    lease_end: dt.datetime | None = None

    @classmethod
    def ask(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: RequestKind,
        member_id: uuid.UUID,
        requested_by_member_id: uuid.UUID,
        now: dt.datetime,
        reason: TextField | None = None,
    ) -> tuple[DataRequest, EntryDraft]:
        """A new request, due in one hour (export) or 30 days (erasure); ``reason`` is the stored text the person
        gave, if any (``Journal.store_text``)."""
        request = cls(
            id=id,
            org_id=org_id,
            kind=kind,
            member_id=member_id,
            requested_by_member_id=requested_by_member_id,
            due_at=now + (EXPORT_DUE if kind is RequestKind.EXPORT else ERASURE_DUE),
            created_at=now,
        )
        return request, request._entry("data_request.created", texts=(reason,) if reason is not None else ())

    @classmethod
    def recreate_after_restore(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: RequestKind,
        member_id: uuid.UUID,
        asked_at: dt.datetime,
        reason: TextField,
    ) -> tuple[DataRequest, EntryDraft]:
        """A request a restore lost, created again by the system (``baton-server data-requests reapply``, D814): the
        same id, kind and member, ``created_at`` the time it was first asked, so ``due_at`` keeps the first deadline;
        its entry says when (``asked_at``) and ``reason`` cites the replaced database's entry. It is never approved:
        an erasure waits for an admin again."""
        request, _ = cls.ask(
            id=id, org_id=org_id, kind=kind, member_id=member_id, requested_by_member_id=member_id, now=asked_at
        )
        payload: dict[str, Any] = {"kind": kind.value, "member": member_id, "asked_at": asked_at}
        return request, EntryDraft("data_request.created", "data_request", id, payload, (reason,))

    # -- an admin's answer to an erasure -------------------------------------------------------------------------

    def require_answerable(self, *, approve: bool) -> None:
        """Only a requested erasure is approved or refused; an export never is (409 ``transition-not-allowed``)."""
        self._require("approve" if approve else "refuse")

    def answer(self, *, approve: bool, by_member_id: uuid.UUID, reason: TextField | None = None) -> EntryDraft:
        """Approve or refuse a requested erasure (see :meth:`require_answerable`)."""
        if approve:
            self._require("approve")
            self.state = RequestState.APPROVED
            self.approved_by_member_id = by_member_id
            return self._entry("data_request.approved", texts=(reason,) if reason is not None else ())
        self._require("refuse")
        if reason is None or reason.text_id is None:
            raise ValueError("a refusal's reason is stored before the request is refused")
        self.state = RequestState.REFUSED
        self.refusal_text_id = reason.text_id
        return self._entry("data_request.refused", texts=(reason,))

    def approve_after_restore(self, reason: TextField) -> EntryDraft:
        """A requested erasure whose approval a restore lost, approved by the system (``erasures reapply``): no
        member approved it in the restored database, so ``approved_by_member_id`` stays empty and ``reason`` says
        why."""
        self._require("approve")
        self.state = RequestState.APPROVED
        self.approved_by_member_id = None
        return self._entry("data_request.approved", texts=(reason,))

    # -- the job -------------------------------------------------------------------------------------------------

    @property
    def due_for_work(self) -> bool:
        """What the job runs: a requested export, an approved erasure."""
        return (self.kind, self.state) in (
            (RequestKind.EXPORT, RequestState.REQUESTED),
            (RequestKind.ERASURE, RequestState.APPROVED),
        )

    def held(self, now: dt.datetime) -> bool:
        """An export the job took whose lease has not ended: the replica that took it may still be reading it."""
        return self.lease_end is not None and now < self.lease_end

    def start(self) -> None:
        self._require("start")
        self.state = RequestState.RUNNING

    def take_export(self, now: dt.datetime) -> dt.datetime | EntryDraft:
        """The job takes a requested export no take holds: the try is counted and the export held for
        ``EXPORT_LEASE``, answering when that lease ends. When ``MAX_TRIES`` tries were counted already (the last one's
        replica died during the read), the export ends ``failed`` instead, answering its ``data_request.failed``.
        Only the job takes an export, so ``take`` and ``fail`` are no events a caller is told it may send."""
        self._require_requested_export("take")
        if self.held(now):
            raise TransitionNotAllowed(MACHINE, self.state.value, "take", ())
        if self.attempts >= MAX_TRIES:
            return self._end_failed()
        self.attempts += 1
        self.lease_end = now + EXPORT_LEASE
        return self.lease_end

    def fail_try(self) -> EntryDraft | None:
        """The try the take counted failed to read or store the export: the lease is released, so the next pass
        tries again, and after the ``MAX_TRIES``-th try the export ends ``failed``, answering its
        ``data_request.failed`` (kind and member only). None while it stays requested."""
        self._require_requested_export("fail")
        self.lease_end = None
        if self.attempts < MAX_TRIES:
            return None
        return self._end_failed()

    def complete(self, now: dt.datetime, reason: TextField | None = None) -> EntryDraft:
        """The job finished: an export's download window opens for 24 hours. ``reason`` says why the system
        completed it, when a restore applied it again."""
        self._require("complete")
        self.state = RequestState.COMPLETED
        self.completed_at = now
        self.lease_end = None
        if self.kind is RequestKind.EXPORT:
            self.download_until = now + DOWNLOAD_WINDOW
        return self._entry("data_request.completed", texts=(reason,) if reason is not None else ())

    # -- the one download ----------------------------------------------------------------------------------------

    def downloadable(self, now: dt.datetime) -> bool:
        return (
            self.kind is RequestKind.EXPORT
            and self.state is RequestState.COMPLETED
            and self.downloaded_at is None
            and self.download_until is not None
            and now < self.download_until
        )

    def issue_link(self, digest: bytes, now: dt.datetime) -> dt.datetime:
        """Keep ``digest`` as the only reference that works (an earlier one stops working); answers when the link
        ends. 404 for an erasure, an export not completed, downloaded or past its window."""
        if not self.downloadable(now) or self.download_until is None:
            raise NotFound(MACHINE)
        self.artifact_ref_hash = digest
        return self.download_until

    def download(self, digest: bytes, now: dt.datetime) -> EntryDraft:
        """The one download with the latest reference: the reference and the window are cleared. 404 for a wrong
        reference and for everything :meth:`issue_link` refuses."""
        stored = self.artifact_ref_hash
        if not self.downloadable(now) or stored is None or not hmac.compare_digest(stored, digest):
            raise NotFound(MACHINE)
        self.artifact_ref_hash = None
        self.download_until = None
        self.downloaded_at = now
        return self._entry("data_request.downloaded", kind=False)

    def expire(self, now: dt.datetime) -> EntryDraft | None:
        """A completed export whose window passed without a download: the reference and the window go (the caller
        deletes the artifact). None when the window is still open or already closed."""
        if self.kind is not RequestKind.EXPORT or self.state is not RequestState.COMPLETED:
            return None
        if self.downloaded_at is not None or self.download_until is None or now < self.download_until:
            return None
        self.artifact_ref_hash = None
        self.download_until = None
        return self._entry("data_request.expired", kind=False)

    def _require_requested_export(self, event: str) -> None:
        if (self.kind, self.state) != (RequestKind.EXPORT, RequestState.REQUESTED):
            raise TransitionNotAllowed(MACHINE, self.state.value, event, ())

    def _end_failed(self) -> EntryDraft:
        self.state = RequestState.FAILED
        self.lease_end = None
        return self._entry("data_request.failed")

    def _require(self, event: str) -> None:
        allowed = _ALLOWED.get((self.kind, self.state), ())
        if event not in allowed:
            raise TransitionNotAllowed(MACHINE, self.state.value, event, allowed)

    def _entry(self, type_: str, *, kind: bool = True, texts: tuple[TextField, ...] = ()) -> EntryDraft:
        payload: dict[str, Any] = {"member": self.member_id}
        if kind:
            payload = {"kind": self.kind.value, **payload}
        return EntryDraft(type_, "data_request", self.id, payload, texts)
