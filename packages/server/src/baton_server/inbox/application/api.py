"""The inbox context's published interface (layout.md rule 3), in the caller's unit of work.

Other contexts deliver here: work and portfolio hand over mentions and notifications, the handoffs and execution
contexts put pending handoffs and waiting decisions in their person's inbox through ``notify``, and the sweeper
expires due requests through ``expire_due``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_server.identity.domain.events import ConnectorTokenExpiring, DeviceRegistered
from baton_server.inbox.application.ports import MentionTarget
from baton_server.inbox.application.services import InboxService
from baton_server.inbox.domain.events import TeamAssignmentTaken
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.ledger.domain.events import ResultRejected
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import sanitize_inline

__all__ = ["InboxApi", "InboxKind", "MentionTarget", "TeamAssignmentTaken"]


@service
class InboxApi:
    def __init__(self, service: InboxService) -> None:
        self.service = service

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
    ) -> Sequence[MentionTarget]:
        return await self.service.mention(
            principal, source_type=source_type, source_id=source_id, text=text, project_id=project_id, ref=ref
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
    ) -> Sequence[InboxItem]:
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
        )

    async def close(
        self, org_id: uuid.UUID, *, ref_type: str, ref_id: str, taken_by_member_id: uuid.UUID | None = None
    ) -> int:
        """Close every open inbox item of one record (a handoff accepted, declined, withdrawn or expired)."""
        return await self.service.close_ref(
            org_id, ref_type=ref_type, ref_id=ref_id, taken_by_member_id=taken_by_member_id
        )

    async def expire_due(self, org_id: uuid.UUID) -> int:
        return await self.service.expire_due(org_id)

    async def open_count(self, principal: Principal) -> int:
        return await self.service.open_count(principal)
