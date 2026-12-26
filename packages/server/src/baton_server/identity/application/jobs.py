"""Identity's scheduled job: the notice 7 days before a connector header token ends (D62, contracts/mcp-auth.md
"Connector header tokens").

Every hour, on one replica (pyfly's cluster lock), the job takes the hour that starts at the database time's whole
hour minus one and announces each live connector token whose end falls in that hour 7 days later, as
``ConnectorTokenExpiring``; the inbox turns it into its member's notice. Consecutive runs cover consecutive hours,
so each token is announced once while the job runs every hour.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.container import service
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.ports import OrganizationRepository, TokenStore
from baton_server.identity.domain.events import ConnectorTokenExpiring
from baton_server.identity.domain.tokens import TokenKind, TokenState
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings

NOTICE_AHEAD = dt.timedelta(days=7)
SLOT = dt.timedelta(hours=1)
PAGE = 500
REQUEST_ID = "job-connector-token-expiry"

_log = get_logger(__name__)


def notice_window(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The ends announced by the run at ``now``: the hour before ``now``'s whole hour, 7 days later."""
    slot = now.replace(minute=0, second=0, microsecond=0)
    return slot - SLOT + NOTICE_AHEAD, slot + NOTICE_AHEAD


@service
class ConnectorTokenExpiryNotices:
    def __init__(
        self, organizations: OrganizationRepository, tokens: TokenStore, facts: FactPublisher, clock: DatabaseClock
    ) -> None:
        self._organizations = organizations
        self._tokens = tokens
        self._facts = facts
        self._clock = clock

    @scheduled(cron="0 * * * *", lock="baton.connector-token-expiry", lock_ttl=dt.timedelta(minutes=50))
    async def run(self) -> int:
        """Announce this hour's ending connector tokens in every organization; returns how many."""
        organizations = await _in_unit(
            TransactionSettings.resolver(REQUEST_ID), self._organizations.list_ids, read_only=True
        )
        announced = 0
        for org_id in organizations:
            try:
                announced += await self.announce(org_id)
            except Exception:
                _log.exception("connector token notices failed", org_id=str(org_id))
        return announced

    async def announce(self, org_id: uuid.UUID) -> int:
        """One organization, in one unit: every live connector token that ends in this run's window."""

        async def work() -> int:
            now = await self._clock.now()
            start, end = notice_window(now)
            announced = 0
            page = PageRequest(limit=PAGE)
            while True:
                chunk = await self._tokens.list(org_id, page, kind=TokenKind.CONNECTOR)
                for token in chunk.items:
                    if (
                        token.kind is TokenKind.CONNECTOR
                        and start <= token.expires_at < end
                        and token.usable_at(now) is TokenState.ACTIVE
                        and token.subject_member_id is not None
                        and token.device_id is not None
                    ):
                        await self._facts.publish(
                            ConnectorTokenExpiring(
                                org_id=org_id,
                                member_id=token.subject_member_id,
                                device_id=token.device_id,
                                token_id=token.id,
                                expires_at=token.expires_at,
                            )
                        )
                        announced += 1
                if chunk.next_cursor is None:
                    return announced
                page = PageRequest.of(PAGE, chunk.next_cursor)

        return await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), work)
