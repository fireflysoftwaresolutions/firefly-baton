"""Whom a ``surface-disabled`` refusal names (R38.25, D521; contracts/openapi.yaml ``Problem.organization`` and
``Problem.contact``), for the authentication filters of REST and ``/mcp`` alike.

Only a credential that resolved to an active member of the organization gets ``organization`` and ``contact``: its
own device, session, connector or OAuth token, or a delegated token for that member. Every 401 comes before the
refusal (D545), so a token that is unknown, ended, of a former member or of a member the sign-in window suspended
never reaches it. A service token without a member, and any refusal whose read of the setting or the admins fails,
keep the refusal naming the surface only. The admins are read at each refusal (D577), in a read-only unit of their
own: the refusal's own unit has already ended.
"""

from __future__ import annotations

from pyfly.container import Provider, service
from pyfly.data.transaction import Isolation, TransactionTemplate
from pyfly.logging import get_logger

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.api import IdentityApi, SurfaceContacts
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import SurfaceRefusals, refused_caller_of, with_refused_caller
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings

_log = get_logger(__name__)


def named(refused: Forbidden, contacts: SurfaceContacts) -> Forbidden:
    """The refusal with ``organization``, ``contact`` and the sentence that ends ``detail``; display names only, each
    name plain text in its slot (``sanitize_inline``) as ``detail`` shows it, and the text as ``shown_contact`` gives
    it: no hidden, bidirectional or control character reaches the refused agent's vendor in either."""
    extensions = {
        **refused.extensions,
        "organization": {"id": encode("org", contacts.org_id), "name": sanitize_inline(contacts.org_name)},
        "contact": {
            "setting": contacts.setting.value,
            "admins": [{"display_name": sanitize_inline(admin.display_name)} for admin in contacts.admins],
            "text": contacts.text,
        },
    }
    return Forbidden(
        f"{refused.detail} {contacts.whom_to_ask}", slug=ProblemType.SURFACE_DISABLED, extensions=extensions
    )


@service
class IdentitySurfaceRefusals(SurfaceRefusals):
    def __init__(self, identity: Provider[IdentityApi]) -> None:
        self._identity = identity

    async def name_contacts(self, refused: Forbidden, request_id: str) -> Forbidden:
        if refused.slug is not ProblemType.SURFACE_DISABLED:
            return refused
        caller = refused_caller_of(refused)
        if caller is None or caller.member_id is None:
            return refused
        org_id, member_id = caller.org_id, caller.member_id
        identity = self._identity.get()

        async def read() -> SurfaceContacts | None:
            return await identity.surface_contacts(org_id, member_id)

        try:
            with bind_transaction_settings(TransactionSettings.system(org_id, request_id)):
                contacts = await TransactionTemplate(isolation=Isolation.REPEATABLE_READ, read_only=True).execute(read)
        except Exception:
            _log.exception("surface contacts unread", org_id=str(org_id), request_id=request_id)
            return refused
        if contacts is None:
            return refused
        return with_refused_caller(named(refused, contacts), caller)
