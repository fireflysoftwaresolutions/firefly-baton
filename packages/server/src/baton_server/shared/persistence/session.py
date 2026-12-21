"""The ambient session: the SQLAlchemy session of the unit of work the calling task runs in.

Ports take no session argument (shared.kernel.transactions): an adapter asks for the open unit's session here, so
every statement runs in the transaction whose ``baton.*`` settings the unit set. Outside a unit there is no session,
and an adapter refuses to run rather than open a transaction without the organization.
"""

from __future__ import annotations

from pyfly.data.transaction import IllegalTransactionStateError, current_unit_of_work
from sqlalchemy.ext.asyncio import AsyncSession


def ambient_session() -> AsyncSession:
    """The session of the open unit of work; raises when the caller runs outside one."""
    unit = current_unit_of_work()
    if unit is None or unit.completed:
        raise IllegalTransactionStateError(
            "No unit of work is open: run the command through UnitOfWork.run, so the organization is set"
        )
    session = unit.resource
    if not isinstance(session, AsyncSession):
        raise IllegalTransactionStateError(f"The open unit of work is not relational ({type(session).__name__})")
    return session
