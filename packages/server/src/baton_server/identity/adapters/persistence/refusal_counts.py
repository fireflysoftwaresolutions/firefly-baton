"""``sign_in_refusal_counts`` (revision 0051, D381): the sign-in refusals of an hour past its first 60, by reason and
provider, kept until the hourly job journals them as ``sign_in.refusals_counted``.

The table is a tenant table under forced row-level security and is not tracked in history: the job's journal entry
is the record. ``count`` is one upsert on ``sign_in_refusal_counts_uq`` (``NULLS NOT DISTINCT``, so the deployment
provider's null is one value); ``take`` deletes and answers the hours before the given one in one statement, so an
hour is journaled once even when two replicas ran the job.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from pyfly.container import component
from sqlalchemy import text

from baton_server.identity.application.org_sign_in import RefusalCount, SignInRefusalCounts
from baton_server.identity.domain.providers import RefusalReason
from baton_server.shared.persistence.statements import unit_session

_COUNT = text(
    "INSERT INTO baton.sign_in_refusal_counts (org_id, hour, reason, provider_id, count) "
    "VALUES (:org_id, :hour, :reason, :provider_id, 1) "
    "ON CONFLICT ON CONSTRAINT sign_in_refusal_counts_uq "
    "DO UPDATE SET count = baton.sign_in_refusal_counts.count + 1"
)
_TAKE = text(
    "DELETE FROM baton.sign_in_refusal_counts WHERE org_id = :org_id AND hour < :before "
    "RETURNING hour, reason, provider_id, count"
)


def _whole_hour(moment: dt.datetime) -> dt.datetime:
    return moment.astimezone(dt.UTC).replace(minute=0, second=0, microsecond=0)


@component
class SqlSignInRefusalCounts(SignInRefusalCounts):
    async def count(
        self, org_id: uuid.UUID, *, hour: dt.datetime, reason: RefusalReason, provider_id: uuid.UUID | None
    ) -> None:
        async with unit_session() as session:
            await session.execute(
                _COUNT,
                {"org_id": org_id, "hour": _whole_hour(hour), "reason": reason.value, "provider_id": provider_id},
            )

    async def take(self, org_id: uuid.UUID, *, before: dt.datetime) -> Sequence[RefusalCount]:
        async with unit_session() as session:
            rows = (await session.execute(_TAKE, {"org_id": org_id, "before": before})).all()
        counts = [
            RefusalCount(row.hour, RefusalReason(row.reason), row.provider_id, row._mapping["count"]) for row in rows
        ]
        return sorted(counts, key=lambda count: (count.hour, count.reason.value, str(count.provider_id or "")))
