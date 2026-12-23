"""Person confirmations of the device CLI (ADR 0047, D169; C-BE-35): the gate the command gateway calls and the three
operations under ``/v1/auth/confirmations``.

- **Refused write.** A device token's write that answered ``person-required`` records, in a unit of its own after
  the write's rollback, a pending confirmation of that exact request (member, device, operation, method, path, the
  sorted query string's digest and the RFC 8785 body digest), valid five minutes from the database's now, with
  baton's summary in ``texts``; at most five pending per member, counted under the member row's lock (429 past that).
  A request outside the confirmable operations, or one the summary cannot name in full, keeps ``person-required``.
- **Retry.** ``X-Baton-Confirmation`` is used in the write's own unit: the row is taken ``FOR UPDATE``, checked
  approved, unused, unexpired and bound to exactly this request, and marked used. Anything else changes nothing,
  so the write answers as an agent's would, and its refusal names a new confirmation.
- **Operations.** ``getPersonConfirmation`` for its member from the console or the asking device's token (404 for
  anyone else); ``approvePersonConfirmation`` from a console session only; ``declinePersonConfirmation`` from the
  console or the asking device. A decision applies once, while pending and unexpired (409 otherwise).
- **Journal.** ``person_confirmation.requested``, ``.approved``, ``.declined`` (with ``by``) and ``.used``, each with
  the operation and the device; the digests and the summary never.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import parse_qsl

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.people import record
from baton_server.identity.application.ports import (
    DeviceRepository,
    MemberRepository,
    PersonConfirmationRepository,
)
from baton_server.identity.domain.confirmations import (
    LIFETIME,
    PENDING_LIMIT,
    POLL_INTERVAL_SECONDS,
    SUMMARY_LIMIT,
    Binding,
    PersonConfirmation,
    summarize,
    typeids_in,
)
from baton_server.identity.domain.devices import Device
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.confirmations import ConfirmableRequest, PersonConfirmationGate
from baton_server.shared.kernel.errors import (
    DomainError,
    Forbidden,
    NotFound,
    PersonRequired,
    RateLimited,
    TransitionNotAllowed,
)
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal

DEVICE_TOKEN = "device"  # noqa: S105 - a token kind, not a secret
SUBJECT = "person_confirmation"


@dataclass(frozen=True, slots=True)
class ConfirmationView:
    """A confirmation as its member reads it: its record, the shown state, the summary, its device and how many
    other confirmations of the member wait."""

    confirmation: PersonConfirmation
    state: str
    summary: str
    device: Device | None
    other_pending: int


def _query_of(query: str) -> dict[str, str]:
    return dict(parse_qsl(query, keep_blank_values=True))


def _decoded(presented: str | None) -> uuid.UUID | None:
    if presented is None:
        return None
    try:
        return decode(presented, "pcf")
    except InvalidTypeIdError:
        return None


@service
class PersonConfirmationService(PersonConfirmationGate):
    def __init__(
        self,
        confirmations: PersonConfirmationRepository,
        members: MemberRepository,
        devices: DeviceRepository,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._confirmations = confirmations
        self._members = members
        self._devices = devices
        self._journal = journal
        self._clock = clock

    # -- the gate --------------------------------------------------------------------------------------------------

    @staticmethod
    def _binding(principal: Principal, request: ConfirmableRequest) -> Binding | None:
        if (
            principal.member_id is None
            or principal.device_id is None
            or request.operation is None
            or request.body_sha256 is None
        ):
            return None
        return Binding(
            member_id=principal.member_id,
            device_id=principal.device_id,
            operation=request.operation,
            method=request.method,
            path=request.path,
            query_sha256=request.query_sha256,
            body_sha256=request.body_sha256,
        )

    async def use(self, principal: Principal, request: ConfirmableRequest) -> bool:
        confirmation_id = _decoded(request.presented)
        binding = self._binding(principal, request)
        if confirmation_id is None or binding is None:
            return False
        confirmation = await self._confirmations.lock(principal.org_id, confirmation_id)
        if confirmation is None or not confirmation.usable_for(binding, await self._clock.now()):
            return False
        if not await self._confirmations.use(principal.org_id, confirmation.id):
            return False
        await self._journal_event(principal, confirmation, "used")
        return True

    async def refuse(self, principal: Principal, request: ConfirmableRequest, refused: PersonRequired) -> DomainError:
        binding = self._binding(principal, request)
        if binding is None:
            return refused
        query = _query_of(request.query)
        ids = typeids_in(request.path, query, request.body)
        summary = summarize(binding.operation, request.path, query, request.body, await self._names(principal, ids))
        if summary is None:
            return refused
        if await self._confirmations.count_pending(principal.org_id, binding.member_id) >= PENDING_LIMIT:
            return await self._too_many(principal, binding.member_id)
        now = await self._clock.now()
        text = await self._journal.store_text(
            principal.org_id, "summary", summary, author_member_id=binding.member_id, limit=SUMMARY_LIMIT
        )
        if text.text_id is None:
            raise RuntimeError("the journal stored the summary without an id")
        confirmation = PersonConfirmation(
            org_id=principal.org_id,
            id=uuid7(),
            member_id=binding.member_id,
            device_id=binding.device_id,
            operation=binding.operation,
            method=binding.method,
            path=binding.path,
            query_sha256=binding.query_sha256,
            body_sha256=binding.body_sha256,
            summary_text_id=text.text_id,
            expires_at=now + LIFETIME,
        )
        await self._confirmations.add(confirmation)
        await self._journal_event(principal, confirmation, "requested")
        pcf = encode("pcf", confirmation.id)
        return Forbidden(
            "Your person confirms this change in the console; send it again with X-Baton-Confirmation once approved.",
            slug=ProblemType.PERSON_CONFIRMATION_REQUIRED,
            extensions={
                "confirmation": {
                    "id": pcf,
                    "console_path": f"/confirm/{pcf}",
                    "expires_at": format_time(confirmation.expires_at),
                    "poll_interval_seconds": POLL_INTERVAL_SECONDS,
                }
            },
        )

    async def _too_many(self, principal: Principal, member_id: uuid.UUID) -> RateLimited:
        """429 with the seconds until the member's oldest pending confirmation ends."""
        pending = await self._confirmations.pending_of(principal.org_id, member_id)
        now = await self._clock.now()
        ends = min((item.expires_at for item in pending), default=now + dt.timedelta(seconds=1))
        wait = max(1, int((ends - now).total_seconds()) + 1)
        return RateLimited(wait, detail="Five confirmations already wait for you in the console; decide those first.")

    async def _names(self, principal: Principal, ids: set[str]) -> Mapping[str, str]:
        members: dict[uuid.UUID, str] = {}
        for value in ids:
            if value.startswith("mbr_"):
                members[decode(value, "mbr")] = value
        if not members:
            return {}
        names = await self._members.display_names(principal.org_id, list(members))
        return {members[member_id]: name for member_id, name in names.items() if member_id in members}

    # -- the three operations --------------------------------------------------------------------------------------

    async def _own(self, principal: Principal, confirmation_id: uuid.UUID, *, lock: bool) -> PersonConfirmation:
        """The caller's own confirmation, from the console or the token of the device that asked; 404 otherwise."""
        found = (
            await self._confirmations.lock(principal.org_id, confirmation_id)
            if lock
            else await self._confirmations.get(principal.org_id, confirmation_id)
        )
        if found is None or principal.member_id is None or found.member_id != principal.member_id:
            raise NotFound("person confirmation")
        console = principal.console_session_id is not None
        asking_device = principal.token_kind == DEVICE_TOKEN and principal.device_id == found.device_id
        if not (console or asking_device):
            raise NotFound("person confirmation")
        return found

    async def view(self, principal: Principal, confirmation_id: uuid.UUID) -> ConfirmationView:
        """getPersonConfirmation."""
        return await self._view(principal, await self._own(principal, confirmation_id, lock=False))

    async def approve(self, principal: Principal, confirmation_id: uuid.UUID) -> ConfirmationView:
        """approvePersonConfirmation: a console session of its member only, which no agent holds."""
        if principal.console_session_id is None:
            raise Forbidden("A person confirmation is approved in the console.")
        found = await self._own(principal, confirmation_id, lock=True)
        return await self._decide(principal, found, approved=True)

    async def decline(self, principal: Principal, confirmation_id: uuid.UUID) -> ConfirmationView:
        """declinePersonConfirmation: its member from the console, or the token of the device that asked."""
        found = await self._own(principal, confirmation_id, lock=True)
        return await self._decide(principal, found, approved=False)

    async def _decide(self, principal: Principal, found: PersonConfirmation, *, approved: bool) -> ConfirmationView:
        decided = await self._confirmations.decide(principal.org_id, found.id, approved=approved)
        if decided is None:
            state = found.shown_state(await self._clock.now())
            event = "approve" if approved else "decline"
            raise TransitionNotAllowed("person confirmation", state, event, [])
        if approved:
            await self._journal_event(principal, decided, "approved")
        else:
            by = "console" if principal.console_session_id is not None else "cli"
            await self._journal_event(principal, decided, "declined", by=by)
        return await self._view(principal, decided)

    async def _view(self, principal: Principal, confirmation: PersonConfirmation) -> ConfirmationView:
        now = await self._clock.now()
        texts = await self._journal.texts(principal.org_id, [confirmation.summary_text_id])
        shown = texts.get(confirmation.summary_text_id)
        summary = shown.body if shown is not None and shown.body else "The summary of this request was erased."
        pending = await self._confirmations.pending_of(principal.org_id, confirmation.member_id)
        device = await self._devices.get(principal.org_id, confirmation.device_id)
        return ConfirmationView(
            confirmation=confirmation,
            state=confirmation.shown_state(now),
            summary=summary,
            device=device,
            other_pending=min(PENDING_LIMIT, sum(1 for item in pending if item.id != confirmation.id)),
        )

    async def _journal_event(
        self, principal: Principal, confirmation: PersonConfirmation, what: str, *, by: str | None = None
    ) -> None:
        payload: dict[str, str] = {"operation": confirmation.operation, "device": str(confirmation.device_id)}
        if by is not None:
            payload["by"] = by
        await record(self._journal, principal, [EntryDraft(f"{SUBJECT}.{what}", SUBJECT, confirmation.id, payload)])
