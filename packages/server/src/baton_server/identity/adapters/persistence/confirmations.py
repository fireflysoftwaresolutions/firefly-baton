"""Person confirmations on PostgreSQL (ADR 0047, D169; data-model.md "Person confirmations"), as a pyfly
``@repository``: a device token's person-only write waits for its person's approval in the console.

A confirmation is written once, decided once (approved or declined while it is pending and unexpired) and used once
(an approved, unexpired one, by the confirmed write's own transaction, after it took the row ``FOR UPDATE``). Every
change is a conditional update that answers whether it applied, so two deciders or two retries never both win.
Expiry is the database's clock: a confirmation is expired once ``expires_at <= now()``. The pending ones of a member
are counted under the member row's lock (at most 5 pending and unexpired), read on
``person_confirmations_pending_ix``. The table is not tracked: a confirmation lives 5 minutes and serves one
request, and the hourly cleanup removes it a day after it expired.

The service that asks and confirms is identity's (the Security engineer's); its port takes this repository as its
base when it is declared, and :class:`PersonConfirmation` is the record the repository answers until then.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import func, insert, literal_column, select, update

from baton_server.identity.adapters.persistence.models import MemberModel, PersonConfirmationModel

PENDING_LIMIT = 5
"""Pending and unexpired confirmations a member may have at once (else 429 rate-limited)."""


class ConfirmationState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DECLINED = "declined"
    USED = "used"


@dataclass(frozen=True, slots=True)
class PersonConfirmation:
    org_id: uuid.UUID
    id: uuid.UUID
    member_id: uuid.UUID
    device_id: uuid.UUID
    operation: str
    method: str
    path: str
    query_sha256: bytes
    """SHA-256 of the request's query string, its parameters sorted by name then value (of the empty string when
    there is none): a write whose target is in its query is confirmed for that target only."""
    body_sha256: bytes
    summary_text_id: uuid.UUID
    expires_at: dt.datetime
    state: ConfirmationState = ConfirmationState.PENDING
    created_at: dt.datetime | None = None
    decided_at: dt.datetime | None = None
    used_at: dt.datetime | None = None


def _confirmation(row: PersonConfirmationModel) -> PersonConfirmation:
    return PersonConfirmation(
        org_id=row.org_id,
        id=row.id,
        member_id=row.member_id,
        device_id=row.device_id,
        operation=row.operation,
        method=row.method,
        path=row.path,
        query_sha256=bytes(row.query_sha256),
        body_sha256=bytes(row.body_sha256),
        summary_text_id=row.summary_text_id,
        expires_at=row.expires_at,
        state=ConfirmationState(row.state),
        created_at=row.created_at,
        decided_at=row.decided_at,
        used_at=row.used_at,
    )


_PENDING = literal_column(f"'{ConfirmationState.PENDING.value}'")
"""The state of ``person_confirmations_pending_ix``'s predicate, as a literal so every plan may use the index."""


@repository
class SqlPersonConfirmations(Repository[PersonConfirmationModel, tuple[uuid.UUID, uuid.UUID]]):
    """``person_confirmations``: the one writer of the table."""

    async def add(self, confirmation: PersonConfirmation) -> None:
        """Insert a pending confirmation; its creation time is the database's."""
        await self._require_session().execute(
            insert(PersonConfirmationModel).values(
                org_id=confirmation.org_id,
                id=confirmation.id,
                member_id=confirmation.member_id,
                device_id=confirmation.device_id,
                operation=confirmation.operation,
                method=confirmation.method,
                path=confirmation.path,
                query_sha256=confirmation.query_sha256,
                body_sha256=confirmation.body_sha256,
                summary_text_id=confirmation.summary_text_id,
                expires_at=confirmation.expires_at,
            )
        )

    async def get(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> PersonConfirmation | None:
        row = await self._require_session().get(
            PersonConfirmationModel, (org_id, confirmation_id), populate_existing=True
        )
        return _confirmation(row) if row is not None else None

    async def lock(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> PersonConfirmation | None:
        """The confirmation with its row ``FOR UPDATE`` until the unit ends: the confirmed write checks it under it."""
        row = await self._require_session().scalar(
            select(PersonConfirmationModel)
            .where(PersonConfirmationModel.org_id == org_id, PersonConfirmationModel.id == confirmation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _confirmation(row) if row is not None else None

    async def count_pending(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """The member's pending and unexpired confirmations, counted under the member row's lock (``FOR NO KEY
        UPDATE``: two requests of one member take turns, and nothing else that reads the member waits)."""
        session = self._require_session()
        await session.execute(
            select(MemberModel.id)
            .where(MemberModel.org_id == org_id, MemberModel.id == member_id)
            .with_for_update(key_share=True)
        )
        counted = await session.scalar(
            select(func.count()).where(
                PersonConfirmationModel.org_id == org_id,
                PersonConfirmationModel.member_id == member_id,
                PersonConfirmationModel.state == _PENDING,
                PersonConfirmationModel.expires_at > func.now(),
            )
        )
        return int(counted or 0)

    async def pending_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[PersonConfirmation]:
        """The member's pending and unexpired confirmations, oldest first (the console's list)."""
        rows = await self._require_session().scalars(
            select(PersonConfirmationModel)
            .where(
                PersonConfirmationModel.org_id == org_id,
                PersonConfirmationModel.member_id == member_id,
                PersonConfirmationModel.state == _PENDING,
                PersonConfirmationModel.expires_at > func.now(),
            )
            .order_by(PersonConfirmationModel.created_at, PersonConfirmationModel.id)
        )
        return [_confirmation(row) for row in rows]

    async def decide(
        self, org_id: uuid.UUID, confirmation_id: uuid.UUID, *, approved: bool
    ) -> PersonConfirmation | None:
        """Approve or decline a pending, unexpired confirmation at the database's time; None when it was decided,
        expired or unknown, so a second decision changes nothing."""
        state = ConfirmationState.APPROVED if approved else ConfirmationState.DECLINED
        row = await self._require_session().scalar(
            update(PersonConfirmationModel)
            .where(
                PersonConfirmationModel.org_id == org_id,
                PersonConfirmationModel.id == confirmation_id,
                PersonConfirmationModel.state == _PENDING,
                PersonConfirmationModel.expires_at > func.now(),
            )
            .values(state=state.value, decided_at=func.now())
            .returning(PersonConfirmationModel)
            .execution_options(synchronize_session=False)
        )
        return _confirmation(row) if row is not None else None

    async def use(self, org_id: uuid.UUID, confirmation_id: uuid.UUID) -> bool:
        """Mark an approved, unexpired confirmation used; False when it is not one (pending, declined, used or
        expired), so it serves one request."""
        result = await self._require_session().execute(
            update(PersonConfirmationModel)
            .where(
                PersonConfirmationModel.org_id == org_id,
                PersonConfirmationModel.id == confirmation_id,
                PersonConfirmationModel.state == ConfirmationState.APPROVED.value,
                PersonConfirmationModel.expires_at > func.now(),
            )
            .values(state=ConfirmationState.USED.value, used_at=func.now())
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]
