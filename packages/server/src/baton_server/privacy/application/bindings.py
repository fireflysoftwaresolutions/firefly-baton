"""The privacy context's ports bound to the contexts that answer them: identity answers ``People`` as it is, and the
inbox carries the notices about a member's data requests (``InboxNotices``)."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from pyfly.container import bean, component, configuration

from baton_protocol.ids import encode
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi, InboxKind
from baton_server.privacy.application.ports import Notices, People

REF_TYPE = "data_request"


@configuration
class PrivacyBindings:
    @bean
    def privacy_people(self, identity: IdentityApi) -> People:
        return identity


@component
class InboxNotices(Notices):
    def __init__(self, inbox: InboxApi) -> None:
        self._inbox = inbox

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
        await self._inbox.notify(
            org_id,
            member_ids=[member_id],
            kind=InboxKind.NOTICE.value,
            ref_type=REF_TYPE,
            ref_id=encode("dsr", request_id),
            summary=summary,
            project_id=None,
            reason=reason,
            reason_author_member_id=reason_author_member_id,
        )

    async def tell_admins_of_request(
        self, org_id: uuid.UUID, admin_ids: Collection[uuid.UUID], request_id: uuid.UUID, summary: str
    ) -> None:
        if not admin_ids:
            return
        await self._inbox.notify(
            org_id,
            member_ids=list(admin_ids),
            kind=InboxKind.NOTICE.value,
            ref_type=REF_TYPE,
            ref_id=encode("dsr", request_id),
            summary=summary,
            project_id=None,
        )

    async def tell_admins(
        self, org_id: uuid.UUID, admin_ids: Collection[uuid.UUID], member_id: uuid.UUID, summary: str
    ) -> None:
        if not admin_ids:
            return
        await self._inbox.notify(
            org_id,
            member_ids=list(admin_ids),
            kind=InboxKind.NOTICE.value,
            ref_type="member",
            ref_id=encode("mbr", member_id),
            summary=summary,
            project_id=None,
        )
