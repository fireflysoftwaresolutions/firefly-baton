"""The data request use cases (ADR 0016 decision 7, D55): asking, reading, an admin's answer to an erasure, the
one-time link and the one download.

Who may do what (``x-baton-authorization`` of each operation):

- **ask**: a member for their own data; an admin for anyone's, as the person. An erasure, and any request for another
  member's data, is the person's own decision: a token an agent holds answers 403 ``person-required``, before the
  other member or their open requests are read. A member has at most one open request of each kind (409).
- **read and list**: the member their own requests; admins and auditors every request of the organization, as the
  person only: a token an agent holds reads its member's own requests, whatever the member's role, as another
  member's history is read only by the person (D135). Anyone else's request answers 404, as an unknown one does.
- **answer**: an admin with a recent sign-in (console sign-in under 15 minutes old, or the admin token); during a
  legal hold an approval answers 409 ``legal-hold``; a refusal needs a reason (422 ``reason-required``), which the
  member reads in their inbox.
- **link and download**: the member themself, as the person: a token an agent holds gets 403 ``person-required``
  for the link and 404 for the download (which answers nothing else); everyone else, and every reference that does
  not work, gets 404.
"""

from __future__ import annotations

import uuid

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.api import require_step_up
from baton_server.identity.domain.events import MemberReactivating
from baton_server.journal.application.api import Journal
from baton_server.privacy.application.ports import DataRequestRepository, Notices, People
from baton_server.privacy.domain.references import DownloadReference, digest_of
from baton_server.privacy.domain.requests import MACHINE, REASON_MAX, DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.events import ChainRef, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal

CONSOLE_PATH = "/my-data"
ERASED = "erased"
APPROVED = "An admin approved your request to erase your personal data; baton erases it within 30 days."
REFUSED = "An admin refused your request to erase your personal data."


def _reads_everyone(principal: Principal) -> bool:
    """Every member's requests are read by an admin or an auditor acting as the person, never by an agent's token."""
    return principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR) and channel_of(principal) is Channel.PERSON


def _member_of(principal: Principal) -> uuid.UUID:
    if principal.member_id is None:
        raise Forbidden("Data requests are a member's.")
    return principal.member_id


def _as_the_person(principal: Principal, what: str) -> None:
    if channel_of(principal) is Channel.AGENT:
        raise PersonRequired(f"Only you can {what}, in the console.", console_path=CONSOLE_PATH)


@service
class DataRequestService:
    def __init__(
        self,
        requests: DataRequestRepository,
        people: People,
        notices: Notices,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._requests = requests
        self._people = people
        self._notices = notices
        self._journal = journal
        self._clock = clock

    async def ask(
        self, principal: Principal, kind: RequestKind, member_id: uuid.UUID | None, reason: str | None
    ) -> DataRequest:
        caller = _member_of(principal)
        target = member_id or caller
        if target != caller and not principal.is_admin():
            raise Forbidden("Only an admin asks for another member's data.")
        if target != caller:
            # before the member and their open request are read, so an agent learns nothing of who asked already
            _as_the_person(principal, "ask for another member's data")
        if kind is RequestKind.ERASURE:
            _as_the_person(principal, "ask for an erasure")
        known = await self._people.members(principal.org_id, [target])
        if target not in known:
            raise NotFound("member")
        if kind is RequestKind.ERASURE and known[target].status == ERASED:
            raise TransitionNotAllowed("member", ERASED, "erase", ())
        open_request = await self._requests.open_of(principal.org_id, target, kind)
        if open_request is not None:
            raise TransitionNotAllowed(MACHINE, open_request.state.value, "ask", ())
        stored = await self._text(principal, reason)
        request, entry = DataRequest.ask(
            id=uuid7(),
            org_id=principal.org_id,
            kind=kind,
            member_id=target,
            requested_by_member_id=caller,
            now=await self._clock.now(),
            reason=stored,
        )
        await self._requests.add(request)
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), [entry], principal.attribution()
        )
        return request

    async def readable(self, principal: Principal, request_id: uuid.UUID) -> DataRequest:
        request = await self._requests.get(principal.org_id, request_id)
        if request is None or not (_reads_everyone(principal) or request.member_id == principal.member_id):
            raise NotFound(MACHINE)
        return request

    async def list(self, principal: Principal, page: PageRequest) -> Page[DataRequest]:
        if _reads_everyone(principal):
            return await self._requests.list(principal.org_id, None, page)
        return await self._requests.list(principal.org_id, _member_of(principal), page)

    async def answer(
        self, principal: Principal, request_id: uuid.UUID, *, approve: bool, reason: str | None
    ) -> DataRequest:
        admin = _member_of(principal)
        require_step_up(principal, await self._clock.now())
        request = await self._requests.lock(principal.org_id, request_id)
        if request is None:
            raise NotFound(MACHINE)
        request.require_answerable(approve=approve)
        if approve:
            await self._require_no_longer_active(principal.org_id, request.member_id)
        if approve and (await self._people.organization(principal.org_id)).legal_hold:
            raise Conflict(
                ProblemType.LEGAL_HOLD, "A legal hold keeps the records an erasure would change; approve it later."
            )
        if not approve and not (reason or "").strip():
            raise ValidationFailed(
                "A refusal says why; the member reads it.",
                errors=[("/reason", "required")],
                slug=ProblemType.REASON_REQUIRED,
            )
        stored = await self._text(principal, reason)
        entry = request.answer(approve=approve, by_member_id=admin, reason=stored)
        await self._requests.save(request)
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), [entry], principal.attribution()
        )
        await self._notices.notify(
            principal.org_id,
            request.member_id,
            request.id,
            APPROVED if approve else REFUSED,
            reason=stored.text if stored is not None else None,
            reason_author_member_id=admin if stored is not None else None,
        )
        return request

    @app_event_listener
    async def on_member_reactivating(self, fact: MemberReactivating) -> None:
        """A member whose erasure is approved stays deactivated until the job erases them (D584): the reactivation
        answers 409 naming the request. The reactivation holds the member's row, which an approval locks after its
        request before it reads the status: an approval that committed first is read here, and one that comes later
        waits for the reactivation and reads the member active."""
        found = await self._requests.open_of(fact.org_id, fact.member_id, RequestKind.ERASURE)
        if found is not None and found.state in (RequestState.APPROVED, RequestState.RUNNING):
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                f"The member's erasure {encode('dsr', found.id)} is approved: they stay deactivated until baton "
                "erases them.",
            )

    async def _require_no_longer_active(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        """An erasure is approved only for a member who is no longer active (R9.10, D579), as UC-22 orders it: the
        admin deactivates the member first. An organization's last active admin, whom deactivation refuses, is so
        never erased. A member already erased has nothing left to erase: the request is refused instead. The
        member's row is locked after the request's, so a reactivation that has not committed yet is waited for and its
        answer read (D584)."""
        found = await self._people.lock_member(org_id, member_id)
        if found is not None and found.status == "active":
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "Deactivate the member first: an erasure is approved only for a member who is no longer active.",
            )
        if found is not None and found.status == ERASED:
            # asked while the job committed the member's erasure under another request: there is nothing left to
            # erase, and an approved request the job refuses would be retried every 30 s for ever
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The member is already erased: refuse this request.")

    async def issue_link(self, principal: Principal, request_id: uuid.UUID) -> tuple[DataRequest, DownloadReference]:
        """A new one-time reference for the member's completed export; an earlier one stops working."""
        request = await self._own(principal, request_id)
        _as_the_person(principal, "download your data")
        reference = DownloadReference.issue()
        request.issue_link(reference.digest, await self._clock.now())
        await self._requests.save(request)
        return request, reference

    async def download(self, principal: Principal, request_id: uuid.UUID, presented: str | None) -> bytes:
        """The artifact, once: the reference, the window and the artifact go in this unit, journaled."""
        digest = digest_of(presented)
        if digest is None:
            raise NotFound(MACHINE)
        request = await self._own(principal, request_id)
        if channel_of(principal) is Channel.AGENT:
            raise NotFound(MACHINE)  # the download answers nothing but 404 to anyone but the person (D55)
        entry = request.download(digest, await self._clock.now())
        content = await self._requests.take_artifact(principal.org_id, request.id)
        if content is None:
            raise NotFound(MACHINE)
        await self._requests.save(request)
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), [entry], principal.attribution()
        )
        return content

    async def _own(self, principal: Principal, request_id: uuid.UUID) -> DataRequest:
        request = await self._requests.lock(principal.org_id, request_id)
        if request is None or principal.member_id is None or request.member_id != principal.member_id:
            raise NotFound(MACHINE)
        return request

    async def _text(self, principal: Principal, reason: str | None) -> TextField | None:
        kept = (reason or "").strip()
        if not kept:
            return None
        return await self._journal.store_text(
            principal.org_id, "reason", kept, author_member_id=principal.member_id, limit=REASON_MAX
        )
