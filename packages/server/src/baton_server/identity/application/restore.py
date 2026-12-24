"""The unit of ``baton-server admins add`` (``identity/adapters/admin_command.py``): after a restore whose
organization's only active admin is a member erased after the restored moment, the operator makes another active
person an admin, so that ``baton-server erasures reapply`` can deactivate and erase that admin
(``MemberService.add_admin_after_restore``, docs/operations/runbooks/restore.md)."""

from __future__ import annotations

import uuid

from pyfly.container import service

from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.people import MemberService
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.retryable import retry_transient

REQUEST_ID = "admins-add"


@service
class RestoreAdmins:
    def __init__(self, people: MemberService) -> None:
        self._people = people

    @retry_transient
    async def add(self, org_id: uuid.UUID, member_id: uuid.UUID, reason: str) -> bool:
        """The member made an admin of the organization in a unit of its own, as ``system``; False when they are an
        admin already."""
        return await _in_unit(
            TransactionSettings.system(org_id, REQUEST_ID),
            lambda: self._people.add_admin_after_restore(org_id, member_id, reason),
        )
