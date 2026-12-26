"""In-memory adapters of the import ports, and the records the importer makes of its hand-built fixture
repository, so the service is tested with exactly what the client sends."""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import json
import uuid
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from pyfly.container import Provider

from baton_import import audit, plan_import
from baton_protocol.ids import decode
from baton_protocol.problems import ProblemType
from baton_server.integration.devkit.ports import (
    Applied,
    AppliedRecord,
    Audience,
    Identity,
    ImportRow,
    NewImport,
    Person,
    RecordVersion,
    Scope,
    Target,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, NotFound, ValidationFailed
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


MACHINE = "ana@m-a1b2c3d4"


def v2(n: int, prev: str, **fields: Any) -> dict[str, Any]:
    """A devkit v2 audit record under its own hash."""
    record: dict[str, Any] = {
        "v": 2,
        "id": f"01AUD{n:021d}",
        "action": "item.update",
        "time": "2026-11-20T10:00:00Z",
        "actor": {"user": "ana", "host": "m-a1b2c3d4"},
        "prev": prev,
        **fields,
    }
    record["hash"] = audit.digest(record)
    return record


def line(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode() + b"\n"


def chain_lines(count: int, prev: str = "", start: int = 1) -> list[bytes]:
    """``count`` v2 records, each linked to the one before it, the first to ``prev``."""
    lines: list[bytes] = []
    for n in range(start, start + count):
        record = v2(n, prev)
        lines.append(line(record))
        prev = record["hash"]
    return lines


def audit_records(root: Path, files: Mapping[str, Sequence[bytes]]) -> list[dict[str, Any]]:
    """The audit records the importer sends for these files (repository paths under ``audit/``), written to
    ``root``: the server is tested with exactly what devkit's files become."""
    for rel, lines in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"".join(lines))
    return [r for r in fixture_records(root) if r["kind"] == "audit_record"]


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
            raise Conflict(ProblemType.IMPORT_OPEN, "An import is already open in this organization.")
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
            1,
        )
        self.rows[row.id] = row
        return row

    async def open_import(self, org_id: uuid.UUID) -> ImportRow | None:
        return next((r for r in self.rows.values() if r.org_id == org_id and r.state == "open"), None)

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

    async def replace_map(self, org_id: uuid.UUID, import_id: uuid.UUID, identity_map: Mapping[str, Any]) -> ImportRow:
        row = self.rows[import_id]
        row = dataclasses.replace(row, identity_map=dict(identity_map), version=row.version + 1)
        self.rows[import_id] = row
        return row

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

    async def chain_heads(self, org_id: uuid.UUID, chains: Sequence[str]) -> Mapping[str, tuple[int, str]]:
        """As the store reads them: each chain's furthest head in the reports of the imports that are not dry runs."""
        heads: dict[str, tuple[int, str]] = {}
        for row in self.rows.values():
            if row.org_id != org_id or row.dry_run:
                continue
            for chain, (position, digest) in ((row.report.get("_state") or {}).get("chains") or {}).items():
                if chain in chains and (chain not in heads or position > heads[chain][0]):
                    heads[chain] = (int(position), str(digest))
        return heads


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
        self.people = {ANA_ID: Person("Ana Lima"), BEN_ID: Person("Ben Okafor")}
        self.audiences: list[list[Scope]] = []

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]

    def of(self, source_id: str) -> tuple[str, Target, Scope | None, Mapping[str, Any], Any]:
        return next(call for call in self.calls if call[1].source_id == source_id)

    async def retention_months(self, org_id: uuid.UUID) -> int:
        return 13

    async def identities(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, Mapping[str, str]]
    ) -> Mapping[str, Identity]:
        """As the identity context resolves them: every entry of the map, each to an active person (404 ``member``
        otherwise), and each identity the records name."""
        out: dict[str, Identity] = {}
        for identity, target in identity_map.items():
            member = decode(str(target["member"]), "mbr")
            person = self.people.get(member)
            if person is None or person.former:
                raise NotFound("member")
            out[identity] = Identity(member, uuid.uuid5(ORG, "device " + identity), False)
        for identity in identities:
            mapped = (identity_map.get(identity) or {}).get("member")
            if mapped is not None:
                out[identity] = Identity(decode(mapped, "mbr"), uuid.uuid5(ORG, "device " + identity), False)
            elif identity in self.known:
                out[identity] = Identity(self.known[identity], uuid.uuid5(ORG, "device " + identity), False)
            else:
                member = self.placeholders.setdefault(identity, uuid.uuid5(ORG, identity))
                out[identity] = Identity(member, uuid.uuid5(ORG, "device " + identity), True)
        return out

    async def person(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Person | None:
        return self.people.get(member_id)

    async def people_named(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Person]:
        return {member_id: self.people[member_id] for member_id in member_ids if member_id in self.people}

    async def members_named(self, org_id: uuid.UUID, entries: Mapping[str, str]) -> Mapping[str, uuid.UUID]:
        """By identity, the person of ``people`` still active whose display name, lowercased with hyphens for spaces,
        is the entry's handle."""
        handles = {
            "-".join(person.display_name.lower().split()): member_id
            for member_id, person in self.people.items()
            if not person.former
        }
        return {identity: handles[handle] for identity, handle in entries.items() if handle in handles}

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

    async def plan(
        self, target: Target, scope: Scope, payload: Mapping[str, Any], approver: uuid.UUID | None
    ) -> Applied:
        return self._call("plan", target, scope, payload, approver)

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

    async def lesson_audience(self, principal: Principal, scopes: Sequence[Scope]) -> Audience:
        """Two people for each project among the scopes, named by their key; the organization's own lessons add
        ten."""
        self.audiences.append(list(scopes))
        projects = tuple(sorted(key for key, project in self.projects.items() if Scope(project_id=project) in scopes))
        organization = Scope() in scopes
        return Audience(2 * len(projects) + (10 if organization else 0), projects, organization)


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

    async def map_changed(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        dry_run: bool,
        map_sha256: str,
        added: int,
        removed: int,
        remapped: int,
    ) -> None:
        self.principals.append(principal)
        payload = {
            "dry_run": dry_run,
            "identity_map_sha256": map_sha256,
            "added": added,
            "removed": removed,
            "remapped": remapped,
        }
        self.entries.append(("import.map_changed", import_id, payload))

    async def ended(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        state: str,
        dry_run: bool,
        counts: Mapping[str, int],
        unverified: int,
    ) -> None:
        self.principals.append(principal)
        payload = {"dry_run": dry_run, "counts": dict(counts), "unverified_audit_records": unverified}
        self.entries.append((f"import.{state}", import_id, payload))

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
