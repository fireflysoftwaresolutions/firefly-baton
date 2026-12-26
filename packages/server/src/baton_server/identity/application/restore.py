"""The unit of ``baton-server admins add`` (``identity/adapters/admin_command.py``): after a restore whose
organization's only active admin is a member erased after the restored moment, the operator makes another active
person an admin, so that ``baton-server erasures reapply`` can deactivate and erase that admin
(``MemberService.add_admin_after_restore``, docs/operations/runbooks/restore.md). Every active admin of the
organization, the new one too, is told in their inbox in the same unit: an admin made from the server host is never
a silent one."""

from __future__ import annotations

import uuid

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.people import MemberService, require_ticket
from baton_server.identity.application.ports import MemberNotices, MemberRepository
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.retryable import retry_transient

REQUEST_ID = "admins-add"
ADMIN_ADDED_NOTICE = (
    "The operator made a member an admin after a restore (ticket {ticket}): the organization's only active admin was "
    "erased after the restored moment. Check the organization's admins."
)


@service
class RestoreAdmins:
    def __init__(self, people: MemberService, members: MemberRepository, notices: MemberNotices) -> None:
        self._people = people
        self._members = members
        self._notices = notices

    @retry_transient
    async def add(self, org_id: uuid.UUID, member_id: uuid.UUID, ticket: str) -> bool:
        """The member made an admin of the organization in a unit of its own, as ``system``, and every active admin
        told, the inbox item referring to the new admin; False, telling nobody, when they are an admin already."""

        async def work() -> bool:
            if not await self._people.add_admin_after_restore(org_id, member_id, ticket):
                return False
            await self._notices.tell(
                org_id,
                sorted(await self._members.active_admin_ids(org_id), key=str),
                summary=ADMIN_ADDED_NOTICE.format(ticket=sanitize_inline(require_ticket(ticket))),
                ref_type="member",
                ref_id=encode("mbr", member_id),
            )
            return True

        return await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), work)
