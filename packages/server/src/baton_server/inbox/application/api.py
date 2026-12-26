"""The inbox context's published interface (layout.md rule 3), in the caller's unit of work.

Other contexts deliver here: work and portfolio hand over mentions and notifications, the handoffs and execution
contexts put pending handoffs and waiting decisions in their person's inbox through ``notify``, and the sweeper
expires due requests through ``expire_due``.

The execution context's playbook runs open a run step's approval requests with ``open_step_approval_requests`` when
every exit criterion but the approvals holds (again for a step nobody could approve, when the project's access
changes, R37.13), withdraw them with ``withdraw_step_approval_requests`` when the step leaves running, and close the
step on ``StepApprovalAnswered`` (ADR 0042 decision 10, ADR 0043).

The knowledge context keeps a standing ask with ``keep_ask`` and ``end_ask``: the lessons a project's agents wrote
that wait for a person, one item per member who may confirm them (D493).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import ItemLockRenewed
from baton_server.identity.domain.events import (
    ConnectorTokenExpiring,
    DeviceRegistered,
    MemberDeactivated,
    MemberDeactivatedWithoutHandoff,
)
from baton_server.inbox.application.asks import StandingAsks
from baton_server.inbox.application.bodies import InboxBodies
from baton_server.inbox.application.ports import MentionTarget, RoleApprovals, StepApprovalFacts, StepApprovalState
from baton_server.inbox.application.services import InboxService
from baton_server.inbox.application.step_approvals import STEP_LEFT_RUNNING, StepApprovalOpening, StepApprovalService
from baton_server.inbox.application.takes import TakeRequests
from baton_server.inbox.domain.events import StepApprovalAnswered, TakeAccepted, TeamAssignmentTaken
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.requests import (
    Decider,
    DeciderBasis,
    PassedOver,
    PassReason,
    Request,
    TakeFor,
    choose_decider,
)
from baton_server.journal.application.api import AsOf
from baton_server.ledger.domain.events import ResultRejected
from baton_server.portfolio.domain.events import ProjectAccessChanged, ProjectArchived
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import sanitize_inline

__all__ = [
    "Decider",
    "DeciderBasis",
    "InboxApi",
    "InboxKind",
    "MentionTarget",
    "PassReason",
    "PassedOver",
    "Request",
    "RoleApprovals",
    "StepApprovalAnswered",
    "StepApprovalFacts",
    "StepApprovalOpening",
    "StepApprovalState",
    "TakeAccepted",
    "TakeFor",
    "TeamAssignmentTaken",
    "choose_decider",
]


@service
class InboxApi:
    def __init__(
        self,
        service: InboxService,
        steps: StepApprovalService,
        takes: TakeRequests,
        bodies: InboxBodies,
        asks: StandingAsks | None = None,
    ) -> None:
        self.service = service
        self.steps = steps
        self.takes = takes
        self._bodies = bodies
        self._asks = asks

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[Request]) -> list[dict[str, Any]]:
        """The contract's ``Request`` bodies of these requests, in their order."""
        views = [await self.service.request_view(request) for request in requests]
        return await self._bodies.requests(org_id, views)

    # -- take requests (D139, R56) -----------------------------------------------------------------------------------

    async def open_take(
        self,
        principal: Principal,
        *,
        unit: str,
        title: str,
        project_id: uuid.UUID | None,
        decider: Decider,
        take_for: TakeFor,
        note: str | None,
    ) -> Request:
        """A take request of ``unit`` (``item:<id>`` or ``step:<stp_ id>``) to the decider the unit's context chose
        with ``choose_decider``, after it checked the limits (``require_take_limits``)."""
        return await self.takes.open(
            principal, unit=unit, title=title, project_id=project_id, decider=decider, take_for=take_for, note=note
        )

    async def open_takes(self, org_id: uuid.UUID, unit: str, *, moment: AsOf | None = None) -> Sequence[Request]:
        """The unit's open take requests, oldest first (``take_requests_open``, a card's ``take_requested``): now, or
        as of ``moment``."""
        return await self.takes.open_about(org_id, unit, moment=moment)

    async def open_take_counts(
        self, org_id: uuid.UUID, units: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, int]:
        """How many open take requests each unit has (My work's steps), now or as of ``moment``, in one statement;
        a unit with none is left out."""
        return await self.takes.open_counts(org_id, units, moment=moment)

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[uuid.UUID]:
        """The open take requests one requester (a person, or one agent) has in a project (R56.7)."""
        return await self.takes.open_of(org_id, project_id, member_id, agent_id)

    async def open_step_approvals_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """The project's open approval requests of run steps, oldest first (the project overview, R58.9)."""
        return await self.steps.open_in_project(org_id, project_id)

    async def open_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Request]:
        """Every open take request of a project, oldest first (the pass-on timer reads their deciders)."""
        return await self.takes.open_in_project(org_id, project_id)

    async def withdraw_takes(self, org_id: uuid.UUID, unit: str, *, reason: str, words: str | None = None) -> int:
        """baton withdraws the unit's open take requests (``taken_by_other``, ``unit_closed``, ``plan_superseded``,
        ``requester_ineligible``), each requester told why in ``words`` or the reason's own."""
        return await self.takes.withdraw(org_id, unit, reason=reason, words=words)

    async def open_takes_by(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Request]:
        """The open take requests the member or one of their agents sent in the projects (every project when None),
        oldest first: what a removal withdraws (the hand-over preview, D190)."""
        return await self.takes.open_by(org_id, member_id, project_ids)

    async def withdraw_takes_of(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        reason: str = "requester_ineligible",
    ) -> int:
        """Every open take request whose requester is the member or one of their agents, in the projects (every
        project when None), withdrawn by baton with ``reason`` (a removal, D190); answers how many."""
        return await self.takes.withdraw_of(org_id, member_id, project_ids, reason=reason)

    async def withdraw_takes_in_project(self, org_id: uuid.UUID, project_id: uuid.UUID, *, reason: str) -> int:
        """Every open take request of a project (``project_archived``)."""
        return await self.takes.withdraw_in_project(org_id, project_id, reason=reason)

    async def pass_take_on(self, org_id: uuid.UUID, request_id: uuid.UUID, decider: Decider) -> Request:
        """Pass an open take request to the next decider (``request.passed``, R56.3)."""
        return await self.takes.pass_on(org_id, request_id, decider)

    # -- run step approvals ------------------------------------------------------------------------------------------

    async def open_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        """The trigger of a step that has every exit criterion but its approvals (R37.9): one request to each member
        who may approve it and has none open, read through ``StepApprovalFacts``; none, and one notice to the run's
        owner, when nobody may (D121). Idempotent: call it again whenever who may approve can have changed."""
        return await self.steps.open_requests(org_id, step_id)

    async def step_approvers(self, org_id: uuid.UUID, step_id: uuid.UUID) -> Mapping[str, frozenset[uuid.UUID]]:
        """For each role whose approvals the step still needs, who may give them now, as its approval requests would
        go to them; an empty set for a role nobody may give, so its needs say so (D121, D848)."""
        return await self.steps.approvers(org_id, step_id)

    async def step_approval_recorded(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        """An approval of the step was recorded and it still waits (approveStep): each approval meets one role only
        (D859), so the requests whose members can no longer give one that counts are withdrawn
        (``approver_ineligible``), and who can give a role still missing is asked, or the run's owner is told that
        nobody can, as at the step's start (D861). An answer in the inbox does the same itself."""
        return await self.steps.approval_recorded(org_id, step_id)

    async def withdraw_step_approval_requests(
        self, org_id: uuid.UUID, step_id: uuid.UUID, reason: str = STEP_LEFT_RUNNING
    ) -> int:
        """The step left running (closed, skipped, blocked, reassigned or ended): its open approval requests are
        withdrawn with ``reason`` (``step_left_running`` by default); answers how many."""
        return await self.steps.withdraw_requests(org_id, step_id, reason)

    @app_event_listener
    async def on_project_access_changed(self, fact: ProjectAccessChanged) -> None:
        """A team, a role in the owning team, visibility or a grant changed: requests of approvers who no longer may
        approve are withdrawn."""
        await self.steps.approvers_changed(fact.org_id, fact.project_id)

    @app_event_listener
    async def on_project_archived(self, fact: ProjectArchived) -> None:
        """An archived project takes no work: its open take requests are withdrawn, and each requester is told why
        (R58.4, D145)."""
        if fact.archived:
            await self.withdraw_takes_in_project(fact.org_id, fact.project_id, reason="project_archived")

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        """A deactivated member approves nothing: their open step approval requests are withdrawn (OQ-83)."""
        await self.steps.member_left(fact.org_id, fact.member_id)

    @app_event_listener
    async def on_member_deactivated_without_handoff(self, fact: MemberDeactivatedWithoutHandoff) -> None:
        """Deactivated again after a restore with no successor: they approve nothing either."""
        await self.steps.member_left(fact.org_id, fact.member_id)

    @app_event_listener
    async def on_result_rejected(self, fact: ResultRejected) -> None:
        """The verification table's "Producer notified": the rejected result in its producer's inbox."""
        if fact.producer_member_id is None:
            return
        await self.service.notify(
            fact.org_id,
            member_ids=[fact.producer_member_id],
            kind=InboxKind.NOTICE.value,
            ref_type="result",
            ref_id=encode("res", fact.result_id),
            summary=f"A {fact.kind} result was rejected; the reason is on the result.",
            project_id=fact.project_id,
            exclude=fact.rejected_by_member_id,
        )

    @app_event_listener
    async def on_device_registered(self, fact: DeviceRegistered) -> None:
        """A new local device or connector in its member's inbox, with a link to revoke it (C-BE-05, C-BE-06)."""
        seen = [sanitize_inline(part) for part in (fact.host, fact.network) if part]
        where = f" ({', from '.join(seen)})" if seen else ""
        await self.service.notify(
            fact.org_id,
            member_ids=[fact.member_id],
            kind=InboxKind.NOTICE.value,
            ref_type="device",
            ref_id=encode("dev", fact.device_id),
            summary=f"A new {sanitize_inline(fact.kind)} device was registered{where}; revoke it if it is not yours.",
            project_id=None,
        )

    @app_event_listener
    async def on_connector_token_expiring(self, fact: ConnectorTokenExpiring) -> None:
        """A connector token ending within 7 days in its member's inbox (D62)."""
        ends = fact.expires_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M")
        await self.service.notify(
            fact.org_id,
            member_ids=[fact.member_id],
            kind=InboxKind.NOTICE.value,
            ref_type="device",
            ref_id=encode("dev", fact.device_id),
            summary=f"A connector token ends at {ends} UTC; issue a new one before then.",
            project_id=None,
        )

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
        written: str | None = None,
    ) -> Sequence[MentionTarget]:
        return await self.service.mention(
            principal,
            source_type=source_type,
            source_id=source_id,
            text=text,
            project_id=project_id,
            ref=ref,
            written=written,
        )

    async def notify(
        self,
        org_id: uuid.UUID,
        *,
        member_ids: Collection[uuid.UUID],
        kind: str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        group_key: str | None = None,
        exclude: uuid.UUID | None = None,
        reason: str | None = None,
        reason_author_member_id: uuid.UUID | None = None,
        waiting_since: dt.datetime | None = None,
        ends_at: dt.datetime | None = None,
        initiative_id: uuid.UUID | None = None,
    ) -> Sequence[InboxItem]:
        """``reason``: a person's text for a reassignment or a break, with its author, kept beside the summary as
        ``InboxItem.reason`` (D258). ``waiting_since`` and ``ends_at``: since when someone waits on the members for
        it and when what it is about ends, as the record gives them (a handoff's expiry), which order the inbox
        (D196); a lock warning's end comes from its group key. ``initiative_id``: the initiative of the record it is
        about, with no project (AC-135)."""
        return await self.service.notify(
            org_id,
            member_ids=member_ids,
            kind=kind,
            ref_type=ref_type,
            ref_id=ref_id,
            summary=summary,
            project_id=project_id,
            group_key=group_key,
            exclude=exclude,
            reason=reason,
            reason_author_member_id=reason_author_member_id,
            waiting_since=waiting_since,
            ends_at=ends_at,
            initiative_id=initiative_id,
        )

    @app_event_listener
    async def on_item_lock_renewed(self, fact: ItemLockRenewed) -> None:
        """A renewed lock's open warnings close in the renewal's unit: they name an end that no longer holds."""
        if fact.holder_member_id is not None:
            await self.service.lock_renewed(fact.org_id, fact.holder_member_id, fact.claim_id)

    async def close(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, taken_by_member_id: uuid.UUID | None = None
    ) -> int:
        """Close every open inbox item of one record (a handoff accepted, declined, withdrawn or expired)."""
        return await self.service.close_ref(
            org_id, ref_type=ref_type, ref_id=ref_id, taken_by_member_id=taken_by_member_id
        )

    async def open_notice_holders(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, summary: str
    ) -> frozenset[uuid.UUID]:
        """The members who still hold an open notice saying ``summary`` about one record, so a caller that says it
        again (a command run once more) tells each person once while their first notice is open."""
        return await self.service.open_notice_holders(org_id, ref_type=ref_type, ref_id=ref_id, summary=summary)

    # -- standing asks (D493) ----------------------------------------------------------------------------------------

    def _standing(self) -> StandingAsks:
        if self._asks is None:
            raise RuntimeError("the inbox was built without its standing asks")
        return self._asks

    async def keep_ask(
        self,
        org_id: uuid.UUID,
        *,
        ref_type: str,
        ref_id: str,
        project_id: uuid.UUID | None,
        member_ids: Collection[uuid.UUID],
        summary: str,
        since: dt.datetime,
    ) -> None:
        """One open notice per member of ``member_ids`` about the record (``ref_type`` one of ``STANDING_ASKS``),
        saying ``summary`` and dated ``since``, with ``open`` as its only action; the other members' open items about
        it close. The same facts again change nothing."""
        await self._standing().keep(
            org_id,
            ref_type=ref_type,
            ref_id=ref_id,
            project_id=project_id,
            member_ids=member_ids,
            summary=summary,
            since=since,
        )

    async def end_ask(self, org_id: uuid.UUID, *, ref_type: str, ref_id: str) -> None:
        """Nothing the ask is about waits any more: every open item about the record closes."""
        await self._standing().end(org_id, ref_type=ref_type, ref_id=ref_id)

    async def expire_due(self, org_id: uuid.UUID) -> int:
        """Expire due requests; a step approval request instead stays open while its step runs (R37.12)."""
        expired = await self.service.expire_due(org_id)
        return expired + await self.steps.sweep(org_id)

    async def open_count(self, principal: Principal) -> int:
        return await self.service.open_count(principal)
