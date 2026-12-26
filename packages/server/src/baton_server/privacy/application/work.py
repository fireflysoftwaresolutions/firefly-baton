"""What the job does with one due data request, in the caller's unit (``jobs.py`` opens one per request).

- **An export** is assembled from every ``PersonalDataSource`` into one JSON document (the contract's
  ``MemberDataExport``: the member, the processing information of article 15(1) in force now, and one list per
  category of the processing notice), stored as the request's artifact and completed; its download window opens for
  24 hours and the member's inbox says so. It takes three units, which the job opens: ``process`` takes the export,
  counts the try and holds it with a lease past the snapshot's limit (D661), and answers ``ExportDue``; ``document``
  reads every category in one read-only snapshot; ``finish_export`` takes the request again and stores the document
  only if the export is still due, so a document another replica read as well is stored once, and the lease goes
  with the completion. When the read or the store fails, ``failed_try`` releases the lease in a unit of its own, so
  the next pass tries again. After the fifth try, failed or never finished because its replica died during the read
  (the lease ended), the export ends ``failed``, journaled ``data_request.failed``, and the member's inbox says so
  (D647).
- **An approved erasure** runs in the design's order (data-model.md, "Retention, partitions and erasure"): identity
  pseudonymizes the member and their devices, unlinks their sign-in identities, erases their texts and rewrites
  their history (journaled ``member.identity_unlinked`` and ``member.erased``); the journal's text erasure runs again,
  which finds nothing left unless identity missed one; then the search documents they wrote, the idempotency rows
  of their tokens and console sessions and their identities in import maps go, and the texts others wrote on their
  data requests, their notices of them and their project grants are erased (D707); then any stored export of theirs.
  The completion is journaled with the member's id only. During a legal hold the erasure waits for a later pass.
- **An export whose window ended** without a download loses its reference and its artifact, journaled
  ``data_request.expired``.
- **A request a restore lost** (``recreate_after_restore``, which ``baton-server data-requests reapply`` runs after
  the erasures, one unit per request, D814) is created again with its id, kind, member and first asked time, so its
  deadline stays, and every active admin is told; it is never approved, under a legal hold too.
- **An erasure a restore lost** (``reapply``, which ``baton-server erasures reapply`` runs after a restore, one unit
  per erasure) runs the same steps for a member whose ``member.erased`` entry the replaced database held, after
  identity deactivates again a member the restored database holds active (to the successor the original deactivation
  named, or to nobody, and then every admin is told), and completes their erasure request if the restored database
  holds one, approved or still waiting for its answer, citing the replaced database's ``member.erased`` entry, so the
  job finds it done. A legal hold makes only the erasure wait: the deactivation is applied again at once, and the
  member's erasure request, created if the restored database lost it, is approved by the system, so the job erases them
  once the hold ends.

Every fact is attributed to ``system``.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pyfly.container import service
from pyfly.logging import get_logger

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.privacy.application.ports import (
    DataRequestRepository,
    ErasureSweep,
    MemberProfiles,
    Notices,
    People,
    PersonalDataSource,
)
from baton_server.privacy.domain.processing import CATEGORIES, ProcessingFacts, processing_section
from baton_server.privacy.domain.requests import DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7

EXPORT_FORMAT = "baton-member-export"
READY = "Your copy of your data is ready: download it from Your data within 24 hours."
NOT_PREPARED = "Your copy of your data could not be prepared: ask for a new one from Your data."
APPROVED_BEFORE_THE_RESTORE = "approved before the restore"
HELD_REASON = "approved before the restore; waits for the legal hold"
"""Why the system approved a held member's erasure request after a restore: the approval was made in the replaced
database, and the job erases the member once the hold ends."""

RECREATED_NOTICE = (
    "A restore lost {kind} request {request} of member {member}, asked {asked}: it is created again with its first "
    "deadline, {due}."
)
"""What every active admin reads of a request created again after a restore: ids and times only."""
APPROVED_BEFORE = " It was approved before the restore: approve it again for it to run."
WINDOW_SLACK = dt.timedelta(hours=1)
"""An entry's time is its transaction's start: one the replaced database committed after the restored moment can carry
a time up to this much earlier than ``since``, the restored database's newest entry before the restore's own writes."""

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ExportDue:
    """An export ``process`` took: the job reads the member's data in a snapshot of its own, then finishes it.
    ``lease_end`` is when the take's hold ends, which ``failed_try`` checks is still the request's."""

    member_id: uuid.UUID
    lease_end: dt.datetime


@dataclass(frozen=True, slots=True)
class ErasedEntry:
    """The replaced database's ``member.erased`` entry an erasure applied again cites: its place in the organization's
    chain and when it was recorded."""

    seq: int
    recorded_at: dt.datetime

    def cited(self) -> str:
        return (
            f"erased after the restored moment: journal entry {self.seq} of the replaced database, recorded "
            f"{format_time(self.recorded_at)}"
        )


@dataclass(frozen=True, slots=True)
class AskedEntry:
    """The replaced database's ``data_request.created`` entry a request created again cites: its place in the
    organization's chain and when it was recorded, the time the request was first asked."""

    seq: int
    recorded_at: dt.datetime

    def cited(self) -> str:
        return (
            f"asked before the restore: journal entry {self.seq} of the replaced database, recorded "
            f"{format_time(self.recorded_at)}"
        )


class Recreated(StrEnum):
    """What creating again, after a restore, a data request the restore lost did."""

    RECREATED = "re-created"
    PRESENT = "present"
    """The restored database holds the request: a second run answers this for every request the first created."""
    ERASED = "erased"
    OPEN_ALREADY = "open already"
    """The member holds another open request of that kind, which the admins answer."""
    ABSENT = "absent"
    """The restored database holds neither the organization nor the member as a person."""
    OUT_OF_WINDOW = "out of window"
    """Asked after the head of the replaced database or the database's now, or over an hour before ``since``, the
    restored database's newest entry before the restore's own writes: the line cannot be one the restore lost."""
    FAILED = "failed"


class Outcome(StrEnum):
    EXPORTED = "exported"
    ERASED = "erased"
    EXPIRED = "expired"
    FAILED = "failed"
    RETRIED = "retried"
    HELD = "held"
    NOTHING = "nothing"


class Reapplied(StrEnum):
    """What applying an erasure again after a restore did with one member."""

    REAPPLIED = "re-applied"
    DEACTIVATED = "deactivated again and re-applied"
    """Active in the restored database: deactivated again first, their work handed to the successor the original
    deactivation named."""
    NO_SUCCESSOR = "deactivated again with no successor and re-applied"
    """Active in the restored database, whose successor it does not hold as an active person: deactivated with no
    handoff, and every admin told to hand their open work to someone."""
    ALREADY_ERASED = "already erased"
    ABSENT = "absent"
    """The restored database does not hold the member: they joined after the recovery point."""
    LAST_ADMIN = "last admin"
    """Active in the restored database and its organization's only active admin there: the last-admin rule refuses the
    deactivation, so nothing changes until the operator makes another active person an admin (``baton-server admins
    add``) and runs the command again."""
    HELD = "held"
    """Their organization is under a legal hold in the restored database: a member it holds active is deactivated
    again all the same (a deactivation touches no personal data), and only the erasure waits for the hold to end,
    with the member's erasure request approved, so the job runs it then."""
    FAILED = "failed"


def no_successor_notice(pseudonym_no: int | None) -> str:
    """What every admin reads about a member deactivated again after a restore with no successor, by the pseudonym
    the erasure gave: their name is gone. Under a legal hold the erasure waits and gives no pseudonym yet, so the
    notice names nobody: the inbox item refers to the member."""
    work = "their open work (items, claims and runs) stays with them until you hand it to another member."
    if pseudonym_no is None:
        return (
            "a member was deactivated again after a restore, with no successor, and their erasure waits for the "
            f"organization's legal hold to end: {work}"
        )
    return f"former member {pseudonym_no} was deactivated again after a restore, with no successor: {work}"


def _cited(erased: ErasedEntry | None) -> dict[str, object]:
    """The log fields of the replaced database's ``member.erased`` entry an erasure applied again: ids and times."""
    if erased is None:
        return {}
    return {"journal_entry": erased.seq, "recorded_at": format_time(erased.recorded_at)}


def _json_value(value: object) -> Any:
    if isinstance(value, dt.datetime):
        return format_time(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    raise TypeError(f"an export holds no {type(value).__name__}")


def encode_document(document: dict[str, Any]) -> bytes:
    """The artifact's bytes: UTF-8 JSON, keys in the order written."""
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), default=_json_value).encode("utf-8")


@service
class DataRequestWork:
    def __init__(
        self,
        requests: DataRequestRepository,
        people: People,
        profiles: MemberProfiles,
        sources: list[PersonalDataSource],
        sweep: ErasureSweep,
        notices: Notices,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._requests = requests
        self._people = people
        self._profiles = profiles
        self._sources = {source.category: source for source in sources}
        missing = sorted(set(CATEGORIES) - set(self._sources))
        if missing:
            raise ValueError(f"no personal data source for {', '.join(missing)}")
        self._sweep = sweep
        self._notices = notices
        self._journal = journal
        self._clock = clock

    async def process(self, org_id: uuid.UUID, request_id: uuid.UUID) -> Outcome | ExportDue:
        """Take the request if no other unit or lease holds it, and do what is due. An export due has its try counted
        and is held with a lease in this unit, then is the job's to read (``document``) and finish (``finish_export``)
        in units of their own; one whose tries are all counted ends ``failed`` here."""
        request = await self._requests.lock(org_id, request_id, skip_locked=True)
        if request is None:
            return Outcome.NOTHING
        now = await self._clock.now()
        if request.kind is RequestKind.EXPORT and request.due_for_work:
            if request.held(now):
                return Outcome.NOTHING
            taken = request.take_export(now)
            await self._requests.save(request)
            if isinstance(taken, EntryDraft):
                await self._not_prepared(request, taken)
                return Outcome.FAILED
            return ExportDue(request.member_id, taken)
        if request.kind is RequestKind.ERASURE and request.due_for_work:
            return await self._erase(request, now)
        expired = request.expire(now)
        if expired is None:
            return Outcome.NOTHING
        await self._requests.take_artifact(org_id, request.id)
        await self._requests.save(request)
        await self._record(org_id, [expired])
        return Outcome.EXPIRED

    async def assemble(self, org_id: uuid.UUID, member_id: uuid.UUID, now: dt.datetime) -> dict[str, Any]:
        """The ``MemberDataExport`` document of the member as it is now."""
        member = await self._profiles.profile(org_id, member_id)
        if member is None:
            raise LookupError(f"member {member_id} is not visible in this unit")
        organization = await self._people.organization(org_id)
        facts = ProcessingFacts(
            organization.privacy_notice,
            organization.retention_months,
            await self._profiles.host_kinds(org_id, member_id),
        )
        data = {category: await self._sources[category].records(org_id, member_id) for category in CATEGORIES}
        return {
            "format": EXPORT_FORMAT,
            "v": 1,
            "generated_at": format_time(now),
            "member": member,
            "processing": processing_section(facts),
            "data": data,
        }

    async def document(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bytes:
        """The export's artifact: the member's ``MemberDataExport`` as the unit's snapshot holds it, encoded."""
        return encode_document(await self.assemble(org_id, member_id, await self._clock.now()))

    async def finish_export(self, org_id: uuid.UUID, request_id: uuid.UUID, document: bytes) -> Outcome:
        """Store the document and complete the export, if it is still due. The row is locked waiting for a unit that
        holds it for a moment (another replica's take that finds the lease held, a request's read): skipping it
        would throw the document away and leave the export to wait out its lease."""
        request = await self._requests.lock(org_id, request_id)
        if request is None or request.kind is not RequestKind.EXPORT or not request.due_for_work:
            return Outcome.NOTHING
        now = await self._clock.now()
        request.start()
        await self._requests.put_artifact(request.org_id, request.id, document)
        entry = request.complete(now)
        await self._requests.save(request)
        await self._record(request.org_id, [entry])
        await self._notices.notify(request.org_id, request.member_id, request.id, READY)
        return Outcome.EXPORTED

    async def failed_try(self, org_id: uuid.UUID, request_id: uuid.UUID, lease_end: dt.datetime) -> Outcome:
        """Release the export after its try failed, if it is still due and the lease is still the one that try's take
        set (a replica past its lease leaves the next take's alone), its row locked waiting for a unit that holds it
        for a moment: the next pass tries again, and after the fifth try it ends ``failed``, journaled, with a notice
        in the member's inbox."""
        request = await self._requests.lock(org_id, request_id)
        if request is None or request.kind is not RequestKind.EXPORT or not request.due_for_work:
            return Outcome.NOTHING
        if request.lease_end != lease_end:
            return Outcome.NOTHING
        failed = request.fail_try()
        await self._requests.save(request)
        if failed is None:
            return Outcome.RETRIED
        await self._not_prepared(request, failed)
        return Outcome.FAILED

    async def _not_prepared(self, request: DataRequest, failed: EntryDraft) -> None:
        await self._record(request.org_id, [failed])
        await self._notices.notify(request.org_id, request.member_id, request.id, NOT_PREPARED)

    async def reapply(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        successor_id: uuid.UUID | None = None,
        erased: ErasedEntry | None = None,
    ) -> Reapplied:
        """Apply again an erasure a restore lost: the member's erasure was journaled in the database the restore
        replaced, after the restored recovery point. The member's row is locked first, as the job's approval and a
        reactivation lock it. A member the restored database does not hold, or holds erased, needs nothing. A member
        still active there was deactivated after that point too: an erasure follows a deactivation (D579), so identity
        deactivates them again first, handing their work to ``successor_id``, the successor the original deactivation
        named, when the restored database holds that member as an active person, else to nobody, and then every admin
        is told; when they are the organization's only active admin there, the last-admin rule would refuse it, so
        nothing changes and the answer is ``LAST_ADMIN``. A legal hold leaves the erasure to the people who set it,
        but not the deactivation, which touches no personal data: a held member never signs in again while the hold
        lasts, and their erasure request is approved by the system (``HELD_REASON``), created first when the restored
        database holds none, so the job erases them once the hold ends and no list has to wait for it. Otherwise the
        member is erased in the job's order, and their erasure request, if the restored database holds one approved
        or waiting for its answer (the approval went with the replaced database), completes as the job would complete
        it, its text citing ``erased``, the replaced database's ``member.erased`` entry."""
        found = await self._people.lock_member(org_id, member_id)
        if found is None:
            return Reapplied.ABSENT
        if found.status == "erased":
            return Reapplied.ALREADY_ERASED
        outcome = Reapplied.REAPPLIED
        if found.status == "active":
            if list(await self._people.active_admin_ids(org_id)) == [member_id]:
                return Reapplied.LAST_ADMIN
            successor = await self._people.deactivate_after_restore(org_id, member_id, successor_id)
            outcome = Reapplied.DEACTIVATED if successor is not None else Reapplied.NO_SUCCESSOR
        if (await self._people.organization(org_id)).legal_hold:
            # The deactivation touches no personal data, so it never waits: only the erasure does.
            if outcome is Reapplied.NO_SUCCESSOR:
                await self._tell_admins(org_id, member_id, no_successor_notice(None))
            await self._hold_erasure(org_id, member_id, erased)
            return Reapplied.HELD
        cited = TextField("reason", erased.cited()) if erased is not None else None
        request = await self._open_erasure(org_id, member_id)
        approved: list[EntryDraft] = []
        if request is not None:
            if request.state is RequestState.REQUESTED:
                approved.append(
                    request.approve_after_restore(cited or TextField("reason", APPROVED_BEFORE_THE_RESTORE))
                )
            request.start()
        pseudonym_no = await self._erase_member(
            org_id, member_id, "erasure re-applied after a restore", request, erased=erased
        )
        if request is not None:
            # The approval is journaled after the sweep, with the completion: the sweep erases the texts on the member's
            # data requests (D707), which would take the citation with it.
            await self._complete_erasure(request, reason=cited, before=approved)
        if outcome is Reapplied.NO_SUCCESSOR:
            await self._tell_admins(org_id, member_id, no_successor_notice(pseudonym_no))
        return outcome

    async def recreate_after_restore(
        self,
        org_id: uuid.UUID,
        request_id: uuid.UUID,
        kind: RequestKind,
        member_id: uuid.UUID,
        asked: AskedEntry,
        *,
        approved: bool,
        head_at: dt.datetime,
        since: dt.datetime,
    ) -> Recreated:
        """Create again a request the restore lost, as the system (ADR 0037 decision 11, D814): asked in the
        replaced database at ``asked`` and still open there (``approved`` when an admin had approved it), whose newest
        entry was recorded at ``head_at``, after a restore whose database's newest entry was recorded at ``since``
        before anything was written to it. Nothing changes for an organization the restored database does not hold, a
        request it holds (``PRESENT``), an asked time outside the window (after ``head_at`` or the database's now, or
        more than ``WINDOW_SLACK`` before ``since``), a member that is not a person
        there, an erased member, or a member with another open request of that kind. Otherwise the request comes back
        with its id, kind, member and first asked time, so its deadline stays (``DataRequest.recreate_after_restore``),
        journaled with the citation of ``asked``, and every active admin is told; it is never approved, under a legal
        hold too, so an edited list erases nobody by itself. An export is due for the job at once."""
        if org_id not in await self._people.organization_ids():
            return Recreated.ABSENT
        if await self._requests.get(org_id, request_id) is not None:
            return Recreated.PRESENT
        if not await self._in_window(asked.recorded_at, head_at, since):
            return Recreated.OUT_OF_WINDOW
        found = await self._people.lock_member(org_id, member_id)
        if found is None or not await self._people.is_person(org_id, member_id):
            return Recreated.ABSENT
        if found.status == "erased":
            return Recreated.ERASED
        if await self._requests.open_of(org_id, member_id, kind) is not None:
            return Recreated.OPEN_ALREADY
        request, created = DataRequest.recreate_after_restore(
            id=request_id,
            org_id=org_id,
            kind=kind,
            member_id=member_id,
            asked_at=asked.recorded_at,
            reason=TextField("reason", asked.cited()),
        )
        await self._requests.add(request)
        await self._record(org_id, [created])
        summary = RECREATED_NOTICE.format(
            kind=kind.value,
            request=encode("dsr", request_id),
            member=encode("mbr", member_id),
            asked=format_time(asked.recorded_at),
            due=format_time(request.due_at),
        )
        admins = sorted(await self._people.active_admin_ids(org_id), key=str)
        await self._notices.tell_admins_of_request(
            org_id, admins, request_id, summary + APPROVED_BEFORE if approved else summary
        )
        return Recreated.RECREATED

    async def _in_window(self, asked_at: dt.datetime, head_at: dt.datetime, since: dt.datetime) -> bool:
        """``since`` is read before any write of the restore: the journal's newest entry would move to now with the
        revocations and erasures applied again first, and with each request this command creates."""
        if asked_at > head_at or asked_at > await self._clock.now():
            return False
        return asked_at >= since - WINDOW_SLACK

    async def _tell_admins(self, org_id: uuid.UUID, member_id: uuid.UUID, summary: str) -> None:
        admins = [admin for admin in await self._people.active_admin_ids(org_id) if admin != member_id]
        await self._notices.tell_admins(org_id, admins, member_id, summary)

    async def _open_erasure(self, org_id: uuid.UUID, member_id: uuid.UUID) -> DataRequest | None:
        """The member's open erasure request, approved or waiting for its answer, its row locked, or None."""
        found = await self._requests.open_of(org_id, member_id, RequestKind.ERASURE)
        if found is None:
            return None
        request = await self._requests.lock(org_id, found.id)
        open_states = (RequestState.REQUESTED, RequestState.APPROVED)
        return request if request is not None and request.state in open_states else None

    async def _hold_erasure(self, org_id: uuid.UUID, member_id: uuid.UUID, erased: ErasedEntry | None) -> None:
        """A held member's erasure request approved by the system, created first when the restored database holds
        none: the restore lost its approval, or the request itself. Its reason cites ``erased``, the replaced
        database's ``member.erased`` entry, when the list names it."""
        request = await self._open_erasure(org_id, member_id)
        if request is not None and request.state is RequestState.APPROVED:
            return
        entries: list[EntryDraft] = []
        if request is None:
            request, created = DataRequest.ask(
                id=uuid7(),
                org_id=org_id,
                kind=RequestKind.ERASURE,
                member_id=member_id,
                requested_by_member_id=member_id,
                now=await self._clock.now(),
            )
            await self._requests.add(request)
            entries.append(created)
        reason = f"{HELD_REASON}; {erased.cited()}" if erased is not None else HELD_REASON
        entries.append(request.approve_after_restore(TextField("reason", reason)))
        await self._requests.save(request)
        await self._record(org_id, entries)

    async def _erase(self, request: DataRequest, now: dt.datetime) -> Outcome:
        org_id, member_id = request.org_id, request.member_id
        if (await self._people.organization(org_id)).legal_hold:
            return Outcome.HELD
        request.start()
        known = await self._people.members(org_id, [member_id])
        if member_id not in known:
            raise LookupError(f"member {member_id} is not visible in this unit")
        await self._erase_member(org_id, member_id, "member erased", request)
        await self._complete_erasure(request, now)
        return Outcome.ERASED

    async def _erase_member(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        message: str,
        request: DataRequest | None,
        *,
        erased: ErasedEntry | None = None,
    ) -> int:
        """The erasure's steps in the design's order: identity, the journal's texts, the sweep, the stored exports;
        answers the pseudonym's number. An erasure a restore lost logs the replaced database's ``member.erased`` entry
        it applied (``erased``), whether or not a request completes with its citation."""
        # Every name identity is about to replace, hers and her devices', now and in their history: baton worded them
        # into inbox summaries
        names = await self._sweep.names(org_id, member_id)
        devices = await self._sweep.device_names(org_id, member_id)
        merged = await self._sweep.merged_identities(org_id, member_id)
        erased_member = await self._people.erase_member(org_id, member_id)
        left_over = await self._journal.erase_member_texts(org_id, member_id)
        pseudonym = f"former member {erased_member.pseudonym_no}"
        swept = await self._sweep.sweep(org_id, member_id, pseudonym, names, devices, merged)
        artifacts = await self._requests.drop_artifacts_of(org_id, member_id)
        _log.info(
            message,
            org_id=str(org_id),
            data_request=encode("dsr", request.id) if request is not None else None,
            texts=erased_member.texts_erased + left_over,
            others_texts=swept.texts,
            search_documents=swept.search_documents,
            idempotency_keys=swept.idempotency_keys,
            imports=swept.imports,
            summaries=swept.summaries,
            artifacts=artifacts,
            **_cited(erased),
        )
        return erased_member.pseudonym_no

    async def _complete_erasure(
        self,
        request: DataRequest,
        now: dt.datetime | None = None,
        *,
        reason: TextField | None = None,
        before: Sequence[EntryDraft] = (),
    ) -> None:
        entry = request.complete(now if now is not None else await self._clock.now(), reason)
        await self._requests.save(request)
        await self._record(request.org_id, [*before, entry])

    async def _record(self, org_id: uuid.UUID, entries: Sequence[EntryDraft]) -> None:
        await self._journal.record(org_id, ChainRef.organization(org_id), entries, Attribution.system(org_id))
