"""In-memory adapters of the import ports, and the records the importer makes of its hand-built fixture
repository, so the service is tested with exactly what the client sends."""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from pyfly.container import Provider

from baton_import import plan_import
from baton_protocol.problems import ProblemType
from baton_server.integration.devkit.ports import (
    Applied,
    AppliedRecord,
    Identity,
    ImportRow,
    NewImport,
    RecordVersion,
    Scope,
    Target,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, ValidationFailed
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Surface
from baton_server.shared.kernel.principal import Scope as TokenScope
from packages.server.tests.unit.shared.clock import START

FIXTURE = Path(__file__).resolve().parents[4] / "devkit-import" / "tests" / "fixtures" / "handoff"
ORG = uuid.UUID("01900000-0000-7000-8000-000000000001")
ANA_ID = uuid.UUID("01900000-0000-7000-8000-0000000000a1")
BEN_ID = uuid.UUID("01900000-0000-7000-8000-0000000000b1")


def principal(member: uuid.UUID = ANA_ID, *, admin: bool = False, stepped_up: bool = False) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({TokenScope.IMPORT, TokenScope.READ}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=member,
        org_role=OrgRole.ADMIN if admin else OrgRole.MEMBER,
        step_up_until=START.replace(hour=11) if stepped_up else None,
    )


def fixture_records(root: Path = FIXTURE) -> list[dict[str, Any]]:
    return [record.wire() for record in plan_import(root).records]


class MemoryImports:
    """``savepoint`` undoes, as the database's does, what its block wrote here and in the ``undo_with`` fakes (the
    targets and the journal share the import's transaction)."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, ImportRow] = {}
        self.records: dict[tuple[str, int], AppliedRecord] = {}
        self.rolled_back = 0
        self._shared: list[object] = []

    def undo_with(self, *fakes: object) -> None:
        self._shared.extend(fakes)

    async def open(self, new: NewImport) -> ImportRow:
        if any(row.state == "open" and row.org_id == new.org_id for row in self.rows.values()):
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "An import is already open in this organization.")
        row = ImportRow(
            new.org_id,
            new.id,
            new.source_system,
            new.source_ref,
            new.source_commit,
            new.dry_run,
            "open",
            dict(new.identity_map),
            {},
            new.started_by_member_id,
            START,
            None,
        )
        self.rows[row.id] = row
        return row

    async def get(self, org_id: uuid.UUID, import_id: uuid.UUID, *, for_update: bool = False) -> ImportRow | None:
        row = self.rows.get(import_id)
        return row if row is not None and row.org_id == org_id else None

    async def page(
        self, org_id: uuid.UUID, request: PageRequest, *, started_by: uuid.UUID | None = None
    ) -> Page[ImportRow]:
        rows = [r for r in self.rows.values() if r.org_id == org_id and started_by in (None, r.started_by_member_id)]
        return Page(rows[: request.limit], None)

    @contextlib.asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        records = dict(self.records)
        states = [copy.deepcopy(vars(fake)) for fake in self._shared]
        try:
            yield
        except Exception:
            self.rolled_back += 1
            self.records = records
            for fake, state in zip(self._shared, states, strict=True):
                vars(fake).clear()
                vars(fake).update(state)
            raise

    async def save_report(self, org_id: uuid.UUID, import_id: uuid.UUID, report: Mapping[str, Any]) -> None:
        self.rows[import_id] = dataclasses.replace(self.rows[import_id], report=dict(report))

    async def finish(
        self, org_id: uuid.UUID, import_id: uuid.UUID, *, state: str, report: Mapping[str, Any]
    ) -> ImportRow:
        row = dataclasses.replace(self.rows[import_id], state=state, report=dict(report), completed_at=START)
        self.rows[import_id] = row
        return row

    async def latest(
        self, org_id: uuid.UUID, source_system: str, source_ids: Sequence[str]
    ) -> Mapping[str, RecordVersion]:
        out: dict[str, RecordVersion] = {}
        for (source_id, version), rec in self.records.items():
            if source_id in source_ids and (source_id not in out or version > out[source_id].source_version):
                out[source_id] = RecordVersion(source_id, version, rec.content_sha256, rec.target_id, rec.record_kind)
        return out

    async def add_records(self, records: Sequence[AppliedRecord]) -> None:
        for rec in records:
            self.records.setdefault((rec.source_id, rec.source_version), rec)


class RecordingTargets:
    """Every call the appliers make, by kind; ``refuse`` makes one source id's call raise a domain refusal."""

    def __init__(self, identities: Mapping[str, uuid.UUID] | None = None) -> None:
        self.calls: list[tuple[str, Target, Scope | None, Mapping[str, Any], Any]] = []
        self.projects: dict[str, uuid.UUID] = {}
        self.initiatives: dict[str, uuid.UUID] = {}
        self.known = dict(identities or {})
        self.placeholders: dict[str, uuid.UUID] = {}
        self.refuse: set[str] = set()
        self.importer = ANA_ID

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]

    def of(self, source_id: str) -> tuple[str, Target, Scope | None, Mapping[str, Any], Any]:
        return next(call for call in self.calls if call[1].source_id == source_id)

    async def retention_months(self, org_id: uuid.UUID) -> int:
        return 13

    async def identities(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, Mapping[str, str]]
    ) -> Mapping[str, Identity]:
        out: dict[str, Identity] = {}
        for identity in identities:
            if identity in self.known:
                out[identity] = Identity(self.known[identity], uuid.uuid5(ORG, "device " + identity), False)
            else:
                member = self.placeholders.setdefault(identity, uuid.uuid5(ORG, identity))
                out[identity] = Identity(member, uuid.uuid5(ORG, "device " + identity), True)
        return out

    async def resolve_projects(self, principal: Principal, keys: Sequence[str]) -> Mapping[str, uuid.UUID]:
        return {key: self.projects[key] for key in keys if key in self.projects}

    async def resolve_initiatives(self, principal: Principal, slugs: Sequence[str]) -> Mapping[str, uuid.UUID]:
        return {slug: self.initiatives[slug] for slug in slugs if slug in self.initiatives}

    def _call(
        self, kind: str, target: Target, scope: Scope | None, payload: Mapping[str, Any], extra: Any = None
    ) -> Applied:
        if target.source_id in self.refuse:
            raise ValidationFailed("The target refused the record.", errors=[("/payload", "refused")])
        self.calls.append((kind, target, scope, payload, extra))
        return Applied("created", uuid.uuid5(ORG, target.source_id))

    async def project(self, target: Target, payload: Mapping[str, Any]) -> Applied:
        applied = self._call("project", target, None, payload)
        self.projects[str(payload["key"])] = applied.target_id
        return applied

    async def note(self, target: Target, project_id: uuid.UUID, payload: Mapping[str, Any]) -> Applied:
        return self._call("note", target, Scope(project_id=project_id), payload)

    async def initiative(self, target: Target, payload: Mapping[str, Any], project_ids: Sequence[uuid.UUID]) -> Applied:
        applied = self._call("initiative", target, None, payload, list(project_ids))
        self.initiatives[str(payload["slug"])] = applied.target_id
        return applied

    async def item(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], assignee: uuid.UUID | None
    ) -> Applied:
        return self._call("item", target, scope, payload, assignee)

    async def plan(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied:
        return self._call("plan", target, scope, payload)

    async def lesson(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], author: uuid.UUID | None
    ) -> Applied:
        applied = self._call("lesson", target, scope, payload, author)
        confirmed = author == self.importer and not payload.get("agent_authored")
        return dataclasses.replace(applied, confirmed=confirmed)

    async def delivery_policy(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied:
        return self._call("delivery_policy", target, scope, payload)

    async def session_line(self, target: Target, scope: Scope, payload: Mapping[str, Any]) -> Applied:
        return self._call("session_line", target, scope, payload)

    async def operation(self, target: Target, payload: Mapping[str, Any]) -> Applied:
        return self._call("operation", target, None, payload)


class Fixed[T]:
    """A ``Provider`` of one object."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


def provider[T](value: T) -> Provider[T]:
    return cast("Provider[T]", Fixed(value))


class RecordingJournal:
    def __init__(self) -> None:
        self.entries: list[tuple[str, uuid.UUID, Mapping[str, Any]]] = []
        self.principals: list[Principal] = []

    async def started(self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, map_sha256: str) -> None:
        self.principals.append(principal)
        self.entries.append(("import.started", import_id, {"dry_run": dry_run, "identity_map_sha256": map_sha256}))

    async def completed(
        self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, counts: Mapping[str, int]
    ) -> None:
        self.principals.append(principal)
        self.entries.append(("import.completed", import_id, {"dry_run": dry_run, "counts": dict(counts)}))

    async def audit_records(
        self, principal: Principal, import_id: uuid.UUID, payloads: Sequence[Mapping[str, Any]]
    ) -> list[uuid.UUID]:
        self.principals.append(principal)
        ids = []
        for payload in payloads:
            self.entries.append(("imported.audit_record", import_id, dict(payload)))
            ids.append(uuid.uuid5(ORG, str(payload["original_hash"])))
        return ids

    def of_type(self, entry_type: str) -> list[Mapping[str, Any]]:
        return [payload for kind, _, payload in self.entries if kind == entry_type]
