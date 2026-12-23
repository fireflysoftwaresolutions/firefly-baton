"""``sign_in_notices_sent`` (revision 0053, D460, AC-395): the admins' once-a-day sign-in notices, one mark per kind,
member, provider and UTC day of database time.

A tenant table under forced row-level security, not tracked in history: the notice in the admins' inbox is the
record. ``first_today`` is one ``INSERT … ON CONFLICT DO NOTHING RETURNING`` on the primary key in the unit that sends
the notice, so of two units that race (a second replica, a retry after a restart) only the one whose insert added
the row sends it, and a unit that rolls back takes its mark with it. The hourly job deletes the days before
yesterday.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.container import component
from sqlalchemy import text

from baton_server.identity.application.org_sign_in import NoticeKind, SignInNoticeMarks
from baton_server.shared.persistence.statements import unit_session

_MARK = text(
    "INSERT INTO baton.sign_in_notices_sent (org_id, kind, member_id, provider_id, day) "
    "VALUES (:org_id, :kind, :member_id, :provider_id, :day) "
    "ON CONFLICT ON CONSTRAINT sign_in_notices_sent_pkey DO NOTHING RETURNING 1"
)
_FORGET = text("DELETE FROM baton.sign_in_notices_sent WHERE org_id = :org_id AND day < :day")


@component
class SqlSignInNoticeMarks(SignInNoticeMarks):
    async def first_today(
        self, org_id: uuid.UUID, *, kind: NoticeKind, member_id: uuid.UUID, provider_id: uuid.UUID, day: dt.date
    ) -> bool:
        async with unit_session() as session:
            added = await session.scalar(
                _MARK,
                {"org_id": org_id, "kind": kind.value, "member_id": member_id, "provider_id": provider_id, "day": day},
            )
        return added is not None

    async def forget_before(self, org_id: uuid.UUID, *, day: dt.date) -> int:
        async with unit_session() as session:
            result = await session.execute(_FORGET, {"org_id": org_id, "day": day})
        return int(result.rowcount)  # type: ignore[attr-defined]
