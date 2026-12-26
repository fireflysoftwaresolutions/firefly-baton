"""The login attempts the deployment's cap counts, for the gauge ``baton_sign_in_attempts_held``.

``console_login_attempts`` precedes any organization (no RLS), so the count runs in a resolver unit, as the cleanup of
the same rows does (``maintenance``). Its predicate is the one the trigger ``console_login_attempts_cap`` refuses an
insert on (migration 0002): attempts created in the last 10 minutes, by the database's clock. It reads at most the
1,000 the cap allows through ``console_login_attempts_age_ix``, one read-only statement every 30 seconds per replica.
"""

from __future__ import annotations

from typing import Final

from pyfly.container import component
from pyfly.data.transaction import TransactionTemplate
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.observability.sign_in import LoginAttemptCount
from baton_server.shared.persistence.statements import unit_session

REQUEST_ID: Final = "sign-in-attempts-held"

_HELD = text("SELECT count(*) FROM baton.console_login_attempts WHERE created_at > now() - interval '10 minutes'")


@component
class HeldLoginAttempts(LoginAttemptCount):
    async def held(self) -> int:
        with bind_transaction_settings(TransactionSettings.resolver(REQUEST_ID)):
            async with TransactionTemplate().transaction(read_only=True), unit_session() as session:
                return int((await session.execute(_HELD)).scalar_one())
