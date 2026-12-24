"""The devkit import's jobs and the records they applied on PostgreSQL (data-model.md, "Imports"), as a pyfly
``@repository`` implementing ``integration.devkit.ports.ImportStore``: the one writer of ``imports`` and
``import_records``.

One open import per organization is the schema's rule (``imports_open_uq``): a second ``open`` fails on the index
and answers ``Conflict`` with the ``import-open`` slug, and ``open_import`` reads the one that is open, so the service
can name it (D337). A record is applied at most once per source version (the primary key): ``add_records`` inserts
``ON CONFLICT DO NOTHING``, and ``latest`` reads each source id's highest version from the same key.
``chain_heads`` reads how far the organization's imports took each devkit audit chain, from their reports' private
state, so a later import's chain check starts there (C-MG-04). ``replace_map`` sets an open import's identity map and
raises its version (updateImport), as the erasure sweep raises it when it rewrites the map.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from sqlalchemy import Integer, Select, Text, column, func, insert, select, true, update
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from baton_protocol.problems import ProblemType
from baton_server.integration.devkit.ports import AppliedRecord, ImportRow, ImportStore, NewImport, RecordVersion
from baton_server.shared.kernel.errors import Conflict
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.persistence.live import _BUFFER as LIVE_BUFFER
from baton_server.shared.persistence.models import ImportModel, ImportRecordModel
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import _JOURNALED as JOURNALED
from baton_server.shared.persistence.retryable import sqlstate
from baton_server.shared.persistence.synchronization import _CALLBACKS as BEFORE_COMMIT
from baton_server.shared.persistence.synchronization import open_unit

OPEN = "open"


def _row(model: ImportModel) -> ImportRow:
    return ImportRow(
        org_id=model.org_id,
        id=model.id,
        source_system=model.source_system,
        source_ref=model.source_ref,
        source_commit=model.source_commit,
        dry_run=model.dry_run,
        state=model.state,
        identity_map=dict(model.identity_map or {}),
        report=dict(model.report or {}),
        started_by_member_id=model.started_by_member_id,
        created_at=model.created_at,
        completed_at=model.completed_at,
        version=model.version,
    )


def _open_taken(error: IntegrityError) -> bool:
    cause = getattr(error.orig, "__cause__", None)
    names = (getattr(cause, "constraint_name", None), getattr(error.orig, "constraint_name", None))
    return sqlstate(error) == "23505" and "imports_open_uq" in names


@repository
class SqlImports(Repository[ImportModel, tuple[uuid.UUID, uuid.UUID]], ImportStore):
    """Import jobs and their applied records."""

    async def open(self, new: NewImport) -> ImportRow:
        """Insert the job in state ``open``; ``Conflict`` when the organization has an open import. The insert runs
        in a savepoint, so the unit stays usable after a refusal."""
        session = self._require_session()
        try:
            async with session.begin_nested():
                model = (
                    await session.scalars(
                        insert(ImportModel)
                        .values(
                            org_id=new.org_id,
                            id=new.id,
                            source_system=new.source_system,
                            source_ref=new.source_ref,
                            source_commit=new.source_commit,
                            dry_run=new.dry_run,
                            state=OPEN,
                            identity_map=dict(new.identity_map),
                            started_by_member_id=new.started_by_member_id,
                        )
                        .returning(ImportModel)
                    )
                ).one()
        except IntegrityError as error:
            if _open_taken(error):
                raise Conflict(ProblemType.IMPORT_OPEN, "An import is already open in this organization.") from error
            raise
        return _row(model)

    async def open_import(self, org_id: uuid.UUID) -> ImportRow | None:
        """The organization's open import, if any (``imports_open_uq`` allows one)."""
        model = await self._require_session().scalar(
            select(ImportModel)
            .where(ImportModel.org_id == org_id, ImportModel.state == OPEN)
            .execution_options(populate_existing=True)
        )
        return _row(model) if model is not None else None

    async def get(self, org_id: uuid.UUID, import_id: uuid.UUID, *, for_update: bool = False) -> ImportRow | None:
        """The job; ``for_update`` locks its row, which serializes the batches of one import."""
        statement = (
            select(ImportModel)
            .where(ImportModel.org_id == org_id, ImportModel.id == import_id)
            .execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        model = await self._require_session().scalar(statement)
        return _row(model) if model is not None else None

    async def page(
        self, org_id: uuid.UUID, request: PageRequest, *, started_by: uuid.UUID | None = None
    ) -> Page[ImportRow]:
        """``listImports``: newest first, then id ascending (``imports_created_ix``); with ``started_by``, only the
        imports that member started."""
        order = sort("created_at")
        after = position(request, ImportModel, org_id=org_id, sort_property="created_at")

        def apply(root: Any, statement: Select[Any]) -> Select[Any]:
            criteria: list[Any] = [root.org_id == org_id]
            if started_by is not None:
                criteria.append(root.started_by_member_id == started_by)
            return statement.where(*criteria)

        spec: Specification[ImportModel] = Specification(apply)
        window = await self.scroll(order, after, size=request.limit, spec=bound(spec, after, order))
        return page_of(window, _row, sort_property="created_at")

    def savepoint(self) -> AbstractAsyncContextManager[None]:
        """A savepoint in the open unit: an exception inside rolls back what the block wrote and propagates, and the
        unit goes on (one refused record does not undo its batch). What the block wrote includes what its journal
        entries left in the unit for its commit: their buffered live events, and the journal position they asked
        for (``baton_commit_position()`` refuses a unit with no entry). Both are taken back with the block."""
        return self._savepoint()

    @contextlib.asynccontextmanager
    async def _savepoint(self) -> AsyncIterator[None]:
        attributes = open_unit().attributes
        buffered = len(attributes.get(LIVE_BUFFER, ()))
        callbacks = set(attributes.get(BEFORE_COMMIT, {}))
        journaled = JOURNALED in attributes
        try:
            async with self._require_session().begin_nested():
                yield
        except BaseException:
            if LIVE_BUFFER in attributes:
                del attributes[LIVE_BUFFER][buffered:]
            pending: dict[str, object] = attributes.get(BEFORE_COMMIT, {})
            for key in set(pending) - callbacks:
                del pending[key]
            if not journaled:
                attributes.pop(JOURNALED, None)
            raise

    async def save_report(self, org_id: uuid.UUID, import_id: uuid.UUID, report: Mapping[str, Any]) -> None:
        result = await self._require_session().execute(
            update(ImportModel)
            .where(ImportModel.org_id == org_id, ImportModel.id == import_id)
            .values(report=dict(report))
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise LookupError(f"import {import_id} does not exist")

    async def replace_map(self, org_id: uuid.UUID, import_id: uuid.UUID, identity_map: Mapping[str, Any]) -> ImportRow:
        """The new identity map, and the version one higher; the service read the row under its lock."""
        model = await self._require_session().scalar(
            update(ImportModel)
            .where(ImportModel.org_id == org_id, ImportModel.id == import_id)
            .values(identity_map=dict(identity_map), version=ImportModel.version + 1)
            .returning(ImportModel)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        if model is None:
            raise LookupError(f"import {import_id} does not exist")
        return _row(model)

    async def finish(
        self, org_id: uuid.UUID, import_id: uuid.UUID, *, state: str, report: Mapping[str, Any]
    ) -> ImportRow:
        """The final state and report, and ``completed_at`` from the database's clock."""
        model = await self._require_session().scalar(
            update(ImportModel)
            .where(ImportModel.org_id == org_id, ImportModel.id == import_id)
            .values(state=state, report=dict(report), completed_at=func.now())
            .returning(ImportModel)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        if model is None:
            raise LookupError(f"import {import_id} does not exist")
        return _row(model)

    async def latest(
        self, org_id: uuid.UUID, source_system: str, source_ids: Sequence[str]
    ) -> Mapping[str, RecordVersion]:
        """The highest applied version of each source id that has one (the primary key, newest version first)."""
        if not source_ids:
            return {}
        record = ImportRecordModel
        rows = await self._require_session().scalars(
            select(record)
            .where(
                record.org_id == org_id,
                record.source_system == source_system,
                record.source_id.in_(sorted(set(source_ids))),
            )
            .ext(distinct_on(record.source_id))
            .order_by(record.source_id, record.source_version.desc())
        )
        return {
            row.source_id: RecordVersion(
                source_id=row.source_id,
                source_version=row.source_version,
                content_sha256=bytes(row.content_sha256),
                target_id=row.target_id,
                record_kind=row.record_kind,
            )
            for row in rows
        }

    async def chain_heads(self, org_id: uuid.UUID, chains: Sequence[str]) -> Mapping[str, tuple[int, str]]:
        """Each chain's furthest head in the private ``_state.chains`` (chain -> [position, hash]) of the
        organization's imports that are not dry runs, the earliest import first among equal positions. One read: the
        organization's imports by the primary key, each report's chains expanded once and kept for these chains."""
        if not chains:
            return {}
        held = (
            func.jsonb_each(ImportModel.report["_state"]["chains"])
            .table_valued(column("key", Text), column("value", JSONB))
            .lateral("held")
        )
        at = held.c.value[0].astext.cast(Integer)
        rows = await self._require_session().execute(
            select(held.c.key, at, held.c.value[1].astext)
            .select_from(ImportModel)
            .join(held, true())
            .where(
                ImportModel.org_id == org_id,
                ImportModel.dry_run.is_(False),
                held.c.key.in_(sorted(set(chains))),
                func.jsonb_typeof(held.c.value) == "array",
            )
            .ext(distinct_on(held.c.key))
            .order_by(held.c.key, at.desc(), ImportModel.created_at, ImportModel.id)
        )
        return {chain: (position, digest) for chain, position, digest in rows}

    async def add_records(self, records: Sequence[AppliedRecord]) -> None:
        """Insert the applied records; one already there (its source version) is kept as it is."""
        if not records:
            return
        await self._require_session().execute(
            pg_insert(ImportRecordModel)
            .values(
                [
                    {
                        "org_id": record.org_id,
                        "source_system": record.source_system,
                        "source_id": record.source_id,
                        "source_version": record.source_version,
                        "record_kind": record.record_kind,
                        "target_id": record.target_id,
                        "import_id": record.import_id,
                        "content_sha256": record.content_sha256,
                    }
                    for record in records
                ]
            )
            .on_conflict_do_nothing(index_elements=["org_id", "source_system", "source_id", "source_version"])
        )
