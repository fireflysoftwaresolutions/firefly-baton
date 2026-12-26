"""Data requests on PostgreSQL (data-model.md, "Imports and data requests"), as a pyfly ``@repository``, the one
writer of ``data_requests``.

One open request of each kind per member is the schema's rule (``data_requests_open_uq``): a second insert fails on
the index and answers ``TransitionNotAllowed``, so two concurrent asks agree. Lists are newest first, then id
(``data_requests_created_ix``, and ``data_requests_member_ix`` for one member's). The job reads what is due without a
lock, leaving out an export whose lease has not ended, and takes each request ``FOR UPDATE SKIP LOCKED``. The
artifact is read and cleared under the row lock.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import Select, and_, delete, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from baton_server.privacy.adapters.persistence.models import DataRequestModel
from baton_server.privacy.application.ports import DataRequestRepository
from baton_server.privacy.domain.requests import MACHINE, DataRequest, RequestKind, RequestState
from baton_server.shared.kernel.errors import TransitionNotAllowed
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.retryable import sqlstate

OPEN = tuple(state.value for state in RequestState if state.open)
OPEN_INDEX = "data_requests_open_uq"


def _request(row: DataRequestModel) -> DataRequest:
    return DataRequest(
        id=row.id,
        org_id=row.org_id,
        kind=RequestKind(row.kind),
        member_id=row.member_id,
        requested_by_member_id=row.requested_by_member_id,
        due_at=row.due_at,
        created_at=row.created_at,
        state=RequestState(row.state),
        approved_by_member_id=row.approved_by_member_id,
        completed_at=row.completed_at,
        artifact_ref_hash=bytes(row.artifact_ref_hash) if row.artifact_ref_hash is not None else None,
        download_until=row.download_until,
        downloaded_at=row.downloaded_at,
        refusal_text_id=row.refusal_text_id,
        attempts=row.attempts,
        lease_end=row.lease_end,
    )


def _mutable(request: DataRequest) -> dict[str, Any]:
    return {
        "state": request.state.value,
        "approved_by_member_id": request.approved_by_member_id,
        "completed_at": request.completed_at,
        "artifact_ref_hash": request.artifact_ref_hash,
        "download_until": request.download_until,
        "downloaded_at": request.downloaded_at,
        "refusal_text_id": request.refusal_text_id,
        "attempts": request.attempts,
        "lease_end": request.lease_end,
    }


def _open_taken(error: IntegrityError) -> bool:
    cause = getattr(error.orig, "__cause__", None)
    names = (getattr(cause, "constraint_name", None), getattr(error.orig, "constraint_name", None))
    return sqlstate(error) == "23505" and OPEN_INDEX in names


def _key(org_id: uuid.UUID, request_id: uuid.UUID) -> Any:
    return and_(DataRequestModel.org_id == org_id, DataRequestModel.id == request_id)


@repository
class SqlDataRequests(Repository[DataRequestModel, tuple[uuid.UUID, uuid.UUID]], DataRequestRepository):
    async def add(self, request: DataRequest) -> None:
        """In a savepoint, so the unit stays usable after the refusal of a second open request."""
        session = self._require_session()
        try:
            async with session.begin_nested():
                await session.execute(
                    insert(DataRequestModel).values(
                        **_mutable(request),
                        org_id=request.org_id,
                        id=request.id,
                        kind=request.kind.value,
                        member_id=request.member_id,
                        requested_by_member_id=request.requested_by_member_id,
                        due_at=request.due_at,
                        created_at=request.created_at,
                    )
                )
        except IntegrityError as error:
            if _open_taken(error):
                raise TransitionNotAllowed(MACHINE, RequestState.REQUESTED.value, "ask", ()) from error
            raise

    async def get(self, org_id: uuid.UUID, request_id: uuid.UUID) -> DataRequest | None:
        row = await self._require_session().scalar(
            select(DataRequestModel).where(_key(org_id, request_id)).execution_options(populate_existing=True)
        )
        return _request(row) if row is not None else None

    async def lock(self, org_id: uuid.UUID, request_id: uuid.UUID, *, skip_locked: bool = False) -> DataRequest | None:
        row = await self._require_session().scalar(
            select(DataRequestModel)
            .where(_key(org_id, request_id))
            .with_for_update(skip_locked=skip_locked)
            .execution_options(populate_existing=True)
        )
        return _request(row) if row is not None else None

    async def save(self, request: DataRequest) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        await self._require_session().execute(
            update(DataRequestModel)
            .where(_key(request.org_id, request.id))
            .values(**_mutable(request))
            .execution_options(synchronize_session=False)
        )

    async def open_of(self, org_id: uuid.UUID, member_id: uuid.UUID, kind: RequestKind) -> DataRequest | None:
        row = await self._require_session().scalar(
            select(DataRequestModel)
            .where(
                DataRequestModel.org_id == org_id,
                DataRequestModel.member_id == member_id,
                DataRequestModel.kind == kind.value,
                DataRequestModel.state.in_(OPEN),
            )
            .limit(1)
        )
        return _request(row) if row is not None else None

    async def list(self, org_id: uuid.UUID, member_id: uuid.UUID | None, page: PageRequest) -> Page[DataRequest]:
        order = sort("created_at")
        after = position(page, DataRequestModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            statement = statement.where(root.org_id == org_id)
            return statement.where(root.member_id == member_id) if member_id is not None else statement

        window = await self.scroll(order, after, size=page.limit, spec=bound(Specification(apply), after, order))
        return page_of(window, _request, sort_property="created_at")

    async def due(self, org_id: uuid.UUID, now: dt.datetime, limit: int) -> list[uuid.UUID]:
        rows = await self._require_session().scalars(
            select(DataRequestModel.id)
            .where(
                DataRequestModel.org_id == org_id,
                or_(
                    and_(
                        DataRequestModel.kind == RequestKind.EXPORT.value,
                        DataRequestModel.state == RequestState.REQUESTED.value,
                        or_(DataRequestModel.lease_end.is_(None), DataRequestModel.lease_end <= now),
                    ),
                    and_(
                        DataRequestModel.kind == RequestKind.ERASURE.value,
                        DataRequestModel.state == RequestState.APPROVED.value,
                    ),
                    DataRequestModel.download_until <= now,
                ),
            )
            .order_by(DataRequestModel.created_at, DataRequestModel.id)
            .limit(limit)
        )
        return list(rows)

    async def put_artifact(self, org_id: uuid.UUID, request_id: uuid.UUID, content: bytes) -> None:
        await self._require_session().execute(
            update(DataRequestModel)
            .where(_key(org_id, request_id))
            .values(artifact=content)
            .execution_options(synchronize_session=False)
        )

    async def take_artifact(self, org_id: uuid.UUID, request_id: uuid.UUID) -> bytes | None:
        """Read under the request's row lock (``lock``), then clear it."""
        session = self._require_session()
        content = await session.scalar(select(DataRequestModel.artifact).where(_key(org_id, request_id)))
        if content is None:
            return None
        await session.execute(
            update(DataRequestModel)
            .where(_key(org_id, request_id))
            .values(artifact=None)
            .execution_options(synchronize_session=False)
        )
        return bytes(content)

    async def drop_artifacts_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        result = await self._require_session().execute(
            update(DataRequestModel)
            .where(
                DataRequestModel.org_id == org_id,
                DataRequestModel.member_id == member_id,
                DataRequestModel.artifact.is_not(None),
            )
            .values(artifact=None, artifact_ref_hash=None, download_until=None)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def delete_finished_before(self, org_id: uuid.UUID, cutoff: dt.datetime) -> int:
        result = await self._require_session().execute(
            delete(DataRequestModel)
            .where(
                DataRequestModel.org_id == org_id,
                or_(
                    and_(
                        DataRequestModel.state == RequestState.COMPLETED.value,
                        DataRequestModel.completed_at < cutoff,
                    ),
                    and_(
                        DataRequestModel.state.in_((RequestState.REFUSED.value, RequestState.FAILED.value)),
                        DataRequestModel.created_at < cutoff,
                    ),
                ),
            )
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]
