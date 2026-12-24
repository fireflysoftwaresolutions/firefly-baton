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

from baton_server.privacy.application.work import DataRequestWork, ErasedEntry, Reapplied
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient, sqlstate

REQUEST_ID = "erasure-reapply"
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
    """A line of the erasure list that is not one erasure; the message names the line."""


def parse_erasures(lines: Iterable[str]) -> list[ListedErasure]:
    """The erasures of a list ``erasures.sql`` wrote, in each organization's journal order; blank lines are skipped
    and the same erasure listed twice counts once. Raises ``ErasureListError`` for the first line that is not an
    object with an organization and a member id, a sequence number of at least 1, an ISO 8601 time and, when it has
    one, a successor's id or null."""
    found: set[ListedErasure] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
            if not isinstance(value, dict):
                raise TypeError("not an object")
            fields: dict[str, object] = value
            seq = fields["seq"]
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                raise ValueError("seq is not a positive integer")
            recorded_at = dt.datetime.fromisoformat(str(fields["recorded_at"]))
            if recorded_at.tzinfo is None:
                raise ValueError("recorded_at has no time zone")
            successor = fields.get("successor")
            found.add(
                ListedErasure(
                    uuid.UUID(str(fields["org"])),
                    seq,
                    uuid.UUID(str(fields["member"])),
                    recorded_at,
                    uuid.UUID(str(successor)) if successor is not None else None,
                )
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ErasureListError(f"line {number} is not an erasure ({error})") from None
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
