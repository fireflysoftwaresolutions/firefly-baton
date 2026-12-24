"""Apply again the member erasures a restore lost (ADR 0037, the backups threat; the processing notice's promise that a
restore re-applies every erasure).

A restore to a moment before the end of the WAL archive, or of a backup without its archive, brings back the personal
data of every member erased after that moment: their ``member.erased`` entry and the erasure itself are gone with the
rest of the later changes. The database the restore replaced, or a copy of it restored to the end of the archive, still
holds those entries. ``deploy/postgres/erasures.sql`` lists them as JSON lines, one per erasure, with ids only, and
the successor the member's last deactivation before it named (null when the list has none)::

    {"org": "<organization uuid>", "member": "<member uuid>", "seq": 1042, "recorded_at": "2026-12-22T09:00:00Z",
     "successor": "<member uuid>"}

and ``baton-server erasures reapply <file>`` (``privacy/adapters/restore_command.py``) hands them to
``ErasureReapplication``, which applies each one in a unit of its own, in each organization's journal order, as its
system attribution: ``DataRequestWork.reapply`` decides what the member needs. One that fails is logged, by its error's
class and SQLSTATE only, and the next one goes on. Running it twice is safe: an erasure applied already answers
``already erased``.

The data requests asked after the restored moment and still open in the replaced database come back after the
erasures (ADR 0037 decision 11, D814): ``deploy/postgres/data-requests.sql`` lists, as ids only, first that database's
newest journal entry, then each open request's creation::

    {"kind": "head", "seq": 98211, "recorded_at": "2026-12-22T09:14:00.000000Z"}
    {"kind": "data_request", "org": "…", "id": "…", "seq": 1042, "recorded_at": "…", "request_kind": "erasure",
     "member": "…", "approved": true}

and ``baton-server data-requests reapply --since <since> <file>`` (``privacy/adapters/data_requests_command.py``)
hands them to ``DataRequestReapplication``, which creates each again in a unit of its own as the system
(``DataRequestWork.recreate_after_restore``), ``since`` being the restored database's newest entry the runbook read
before any write. Any malformed line refuses the whole list.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pyfly.container import service
from pyfly.data import Isolation, transactional
from pyfly.logging import get_logger

from baton_server.privacy.application.work import AskedEntry, DataRequestWork, ErasedEntry, Reapplied, Recreated
from baton_server.privacy.domain.requests import RequestKind
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient, sqlstate

REQUEST_ID = "erasure-reapply"
RECREATE_REQUEST_ID = "data-request-reapply"
_log = get_logger(__name__)


@dataclass(frozen=True, slots=True, order=True)
class ListedErasure:
    """One ``member.erased`` entry of the replaced database: its organization, its member, its place in the
    organization's chain and when it was recorded; and the successor the member's last deactivation before it named,
    for a member the restored database still holds active."""

    org_id: uuid.UUID
    seq: int
    member_id: uuid.UUID
    recorded_at: dt.datetime
    successor_id: uuid.UUID | None = field(default=None, compare=False)


class ErasureListError(ValueError):
    """A line of the erasure list that is not one erasure; the message names the line and the field, never the
    field's value."""


class _Fields(dict[str, object]):
    """A line's fields, remembering the last one read: a refused line is named by its field, since the error's own text
    can quote the value (an enum's, ``fromisoformat``'s), an email among them."""

    reading: str = ""

    def __getitem__(self, name: str, /) -> object:
        self.reading = name
        return super().__getitem__(name)


def _refused(fields: _Fields) -> str:
    return fields.reading or "not a JSON object"


def _optional_id(fields: _Fields, name: str) -> uuid.UUID | None:
    """The id the field holds; None when the line has no such field or holds null."""
    if name not in fields:
        return None
    value = fields[name]
    return uuid.UUID(str(value)) if value is not None else None


def parse_erasures(lines: Iterable[str]) -> list[ListedErasure]:
    """The erasures of a list ``erasures.sql`` wrote, in each organization's journal order; blank lines are skipped
    and the same erasure listed twice counts once. Raises ``ErasureListError`` for the first line that is not an
    object with an organization and a member id, a sequence number of at least 1, an ISO 8601 time and, when it has
    one, a successor's id or null."""
    found: set[ListedErasure] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        fields = _Fields()
        try:
            value = json.loads(line)
            if not isinstance(value, dict):
                raise TypeError("not an object")
            fields = _Fields(value)
            seq = fields["seq"]
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                raise ValueError("seq is not a positive integer")
            recorded_at = _zoned(fields["recorded_at"])
            successor_id = _optional_id(fields, "successor")
            found.add(
                ListedErasure(
                    uuid.UUID(str(fields["org"])), seq, uuid.UUID(str(fields["member"])), recorded_at, successor_id
                )
            )
        except (KeyError, TypeError, ValueError):
            raise ErasureListError(f"line {number} is not an erasure ({_refused(fields)})") from None
    return sorted(found)


@dataclass(frozen=True, slots=True)
class ReappliedErasure:
    erasure: ListedErasure
    outcome: Reapplied


@service
class ErasureReapplication:
    def __init__(self, work: DataRequestWork) -> None:
        self._work = work

    async def reapply(self, erasures: Sequence[ListedErasure]) -> list[ReappliedErasure]:
        """Each listed erasure applied again, in the order given, with what it needed."""
        done: list[ReappliedErasure] = []
        for erasure in erasures:
            with bind_transaction_settings(TransactionSettings.system(erasure.org_id, REQUEST_ID)):
                try:
                    outcome = await self._one(erasure)
                except Exception as error:
                    # The class and the SQLSTATE only: a message or a traceback can quote column values (D816).
                    _log.error(
                        "erasure re-application failed",
                        org_id=str(erasure.org_id),
                        member_id=str(erasure.member_id),
                        error=type(error).__name__,
                        sqlstate=sqlstate(error),
                    )
                    outcome = Reapplied.FAILED
            done.append(ReappliedErasure(erasure, outcome))
        return done

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _one(self, erasure: ListedErasure) -> Reapplied:
        entry = ErasedEntry(erasure.seq, erasure.recorded_at)
        return await self._work.reapply(erasure.org_id, erasure.member_id, erasure.successor_id, entry)


@dataclass(frozen=True, slots=True)
class ListedHead:
    """The replaced database's newest journal entry: no request it lost was asked after it."""

    seq: int
    recorded_at: dt.datetime


@dataclass(frozen=True, slots=True, order=True)
class ListedDataRequest:
    """One request the replaced database holds open: its organization, the place of its ``data_request.created``
    entry in the organization's chain, its id, when it was asked, its kind and member, and whether an admin had
    approved it."""

    org_id: uuid.UUID
    seq: int
    id: uuid.UUID
    recorded_at: dt.datetime
    kind: RequestKind
    member_id: uuid.UUID
    approved: bool


@dataclass(frozen=True, slots=True)
class DataRequestList:
    head: ListedHead
    requests: list[ListedDataRequest]


class DataRequestListError(ValueError):
    """A list ``data-requests.sql`` did not write: the message names the line and the field, never the field's value,
    or says the head line is missing."""


def parse_data_requests(lines: Iterable[str]) -> DataRequestList:
    """The head and the requests of a list ``data-requests.sql`` wrote, the requests in each organization's journal
    order; blank lines are skipped and the same request listed twice counts once. Raises ``DataRequestListError`` for
    the first line that is not an object of kind ``head`` (a sequence number of at least 1 and an ISO 8601 time with a
    zone) or ``data_request`` (UUIDs for the organization, the request and the member, a sequence number of at least 1,
    an ISO 8601 time with a zone, ``request_kind`` ``export`` or ``erasure`` and ``approved`` true or false), and for
    a list with no head line or more than one."""
    heads: list[ListedHead] = []
    found: set[ListedDataRequest] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        fields = _Fields()
        try:
            value = json.loads(line)
            if not isinstance(value, dict):
                raise TypeError("not an object")
            fields = _Fields(value)
            kind = fields["kind"]
            if kind == "head":
                heads.append(ListedHead(_seq(fields), _zoned(fields["recorded_at"])))
                continue
            if kind != "data_request":
                raise ValueError("kind is not head or data_request")
            approved = fields["approved"]
            if not isinstance(approved, bool):
                raise ValueError("approved is not true or false")
            found.add(
                ListedDataRequest(
                    uuid.UUID(str(fields["org"])),
                    _seq(fields),
                    uuid.UUID(str(fields["id"])),
                    _zoned(fields["recorded_at"]),
                    RequestKind(str(fields["request_kind"])),
                    uuid.UUID(str(fields["member"])),
                    approved,
                )
            )
        except (KeyError, TypeError, ValueError):
            raise DataRequestListError(f"line {number} is not a data request ({_refused(fields)})") from None
    if len(heads) != 1:
        raise DataRequestListError(f"the list has {len(heads)} head lines, not one")
    return DataRequestList(heads[0], sorted(found))


def _seq(fields: dict[str, object]) -> int:
    seq = fields["seq"]
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise ValueError("seq is not a positive integer")
    return seq


def _zoned(value: object) -> dt.datetime:
    moment = dt.datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        raise ValueError("the time has no time zone")
    return moment


@dataclass(frozen=True, slots=True)
class RecreatedRequest:
    request: ListedDataRequest
    outcome: Recreated


@service
class DataRequestReapplication:
    def __init__(self, work: DataRequestWork) -> None:
        self._work = work

    async def reapply(self, listing: DataRequestList, *, since: dt.datetime) -> list[RecreatedRequest]:
        """Each listed request created again, in the order given, each in a unit of its own as the system, within the
        window that ``since`` (the restored database's newest entry before any write) and the list's head bound; one
        that fails is logged, by its kind, organization and id and its error's class and SQLSTATE only (D816), and the
        next goes on."""
        done: list[RecreatedRequest] = []
        for request in listing.requests:
            with bind_transaction_settings(TransactionSettings.system(request.org_id, RECREATE_REQUEST_ID)):
                try:
                    outcome = await self._one(request, listing.head, since)
                except Exception as error:
                    _log.error(
                        "data request re-creation failed",
                        request_kind=request.kind.value,
                        org_id=str(request.org_id),
                        request_id=str(request.id),
                        error=type(error).__name__,
                        sqlstate=sqlstate(error),
                    )
                    outcome = Recreated.FAILED
            done.append(RecreatedRequest(request, outcome))
        return done

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _one(self, request: ListedDataRequest, head: ListedHead, since: dt.datetime) -> Recreated:
        asked = AskedEntry(request.seq, request.recorded_at)
        return await self._work.recreate_after_restore(
            request.org_id,
            request.id,
            request.kind,
            request.member_id,
            asked,
            approved=request.approved,
            head_at=head.recorded_at,
            since=since,
        )
