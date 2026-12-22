"""The import jobs (ADR 0015 decision 2): open, apply batches of records once each, complete.

A batch is one unit. Its records are checked first: shape, the secrets the server finds in them (redacted, and
counted with the importer's own redactions), and the devkit audit chain (``chain.verify``; a record that fails
refuses the batch). Then each record is compared with the highest version of its source id the organization
applied (``import_records``): the same content is ``unchanged``, an older version is ``skipped``, anything else is
applied by its kind's applier in a savepoint and recorded, so a second import of the same repository changes nothing
(R32.5) and a refused record undoes only itself. A dry run applies its batch the same way inside a savepoint it
always rolls back, so it meets every refusal the import would, and keeps nothing but its report (R32.7). The
report's counts are per kind; its private ``_state`` (each audit chain's last checked record, the lessons confirmed,
the projects and initiatives a dry run applied) is never answered.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import Provider, service

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_protocol.problems import ProblemType
from baton_server.integration.devkit import chain
from baton_server.integration.devkit.appliers import (
    APPLIERS,
    Batch,
    RefusedError,
    audit_entry,
    identities_of,
    parse_time,
)
from baton_server.integration.devkit.ports import (
    AppliedRecord,
    Identity,
    ImportJournal,
    ImportRow,
    ImportStore,
    ImportTargets,
    NewImport,
)
from baton_server.integration.devkit.secrets import Redactor, markers
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, DomainError, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, Scope

KINDS = (
    "project",
    "note",
    "initiative",
    "item",
    "plan",
    "session_line",
    "lesson",
    "delivery_policy",
    "audit_record",
    "operation",
)
PREFIXES = {
    "project": "project:",
    "note": "note:",
    "initiative": "initiative:",
    "item": "item:",
    "plan": ("plan:", "doc:"),
    "session_line": "session:",
    "lesson": "lesson:",
    "delivery_policy": "policy:",
    "audit_record": "audit:",
    "operation": "operation:",
}
MAX_PROBLEMS = 1000
MAX_BREAKS = 2000
AUDIT_FILE = re.compile(r"audit/[^/]{1,200}/[0-9]{4}-[0-9]{2}\.jsonl")
BREAK_KINDS = ("edited", "unlinked", "unreadable")
MAX_BATCH = 500
OUTCOMES = ("created", "updated", "unchanged", "skipped")
# What the records of a dry run's later batches resolve by key: applied again at the start of each of its batches.
REPLAYED = frozenset({"project", "initiative"})


class _DryRunUndoneError(Exception):
    """Ends a dry-run batch's savepoint, so that everything the batch wrote rolls back."""


def content_sha256(record: Mapping[str, Any]) -> bytes:
    """What decides whether a source changed: its kind, id, version, payload and changelog (not its file or
    commit, which a rename or a later commit changes without changing the record)."""
    body = {key: record.get(key) for key in ("kind", "source_id", "source_version", "payload", "changelog")}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "surrogatepass")
    ).digest()


def empty_report() -> dict[str, Any]:
    return {
        "counts": {},
        "unmapped_identities": [],
        "secrets_redacted": 0,
        "chain_breaks": [],
        "older_than_retention": 0,
        "problems": [],
        "_state": {"chains": {}, "lessons": {"confirmed": 0, "unconfirmed": 0}, "planned": []},
    }


def public(report: Mapping[str, Any]) -> dict[str, Any]:
    """The report as the contract's ``ImportReport``: without the private state."""
    base = empty_report()
    base.update({key: value for key, value in report.items() if not key.startswith("_")})
    base.pop("_state", None)
    return base


IDENTITY_MAP_DOMAIN = b"baton-identity-map-v1\n"


def map_sha256(identity_map: Mapping[str, Any]) -> str:
    """``import.started.identity_map_sha256``: SHA-256 of ``baton-identity-map-v1\\n`` and the map as received in
    RFC 8785 form. Its keys and values are strings, which Python's sorted compact JSON writes as JCS does."""
    body = json.dumps(identity_map, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(IDENTITY_MAP_DOMAIN + body).hexdigest()


@service
class ImportService:
    """``targets`` is resolved when a batch needs it (a pyfly ``Provider``), as the hook endpoints resolve the
    ledger: the targets reach every other context's API."""

    def __init__(
        self, store: ImportStore, targets: Provider[ImportTargets], journal: ImportJournal, clock: DatabaseClock
    ) -> None:
        self._store = store
        self._targets_of = targets
        self._journal = journal
        self._clock = clock

    @property
    def _targets(self) -> ImportTargets:
        return self._targets_of.get()

    # -- access ------------------------------------------------------------------------------------------------

    @staticmethod
    def _require_scope(principal: Principal) -> uuid.UUID:
        if not principal.has_scope(Scope.IMPORT):
            raise Forbidden("Imports need a token with the import scope.")
        if principal.member_id is None:
            raise Forbidden("An import is started by a member.")
        return principal.member_id

    async def _own(self, principal: Principal, import_id: uuid.UUID, *, for_update: bool = False) -> ImportRow:
        self._require_scope(principal)
        row = await self._store.get(principal.org_id, import_id, for_update=for_update)
        if row is None or (row.started_by_member_id != principal.member_id and not principal.is_admin()):
            raise NotFound("import")
        return row

    # -- create ------------------------------------------------------------------------------------------------

    async def create(
        self,
        principal: Principal,
        *,
        source_ref: str,
        source_commit: str | None,
        dry_run: bool,
        identity_map: Mapping[str, Mapping[str, str]],
        chain_breaks: Sequence[Mapping[str, Any]] = (),
    ) -> ImportRow:
        """Admins import anyone's history, after a recent sign-in (the identity map in the body is the approval,
        C-MG-02); a member without admin imports their own data, every identity mapped to themself. The chain
        breaks the importer found are the report's from the start (ADR 0047), and hold every batch to them."""
        member_id = self._require_scope(principal)
        _check_map(identity_map)
        report = empty_report()
        report["chain_breaks"] = _breaks(chain_breaks)
        others = [identity for identity, target in identity_map.items() if _member_of(target) != member_id]
        if others and not (principal.is_admin() and principal.stepped_up(await self._clock.now())):
            raise Forbidden(
                "Mapping identities to other members needs an admin with a recent sign-in.",
                slug=ProblemType.RECENT_SIGN_IN_REQUIRED if principal.is_admin() else None,
            )
        row = await self._store.open(
            NewImport(principal.org_id, uuid7(), source_ref, source_commit, dry_run, dict(identity_map), member_id)
        )
        await self._store.save_report(principal.org_id, row.id, report)
        await self._journal.started(_imported(principal), row.id, dry_run=dry_run, map_sha256=map_sha256(identity_map))
        return dataclasses.replace(row, report=report)

    async def get(self, principal: Principal, import_id: uuid.UUID) -> ImportRow:
        return await self._own(principal, import_id)

    async def page(self, principal: Principal, request: PageRequest) -> Page[ImportRow]:
        member_id = self._require_scope(principal)
        return await self._store.page(principal.org_id, request, started_by=None if principal.is_admin() else member_id)

    # -- batches -----------------------------------------------------------------------------------------------

    async def batch(
        self, principal: Principal, import_id: uuid.UUID, records: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        row = await self._own(principal, import_id, for_update=True)
        if row.state != "open":
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The import is no longer open.")
        if not 1 <= len(records) <= MAX_BATCH:
            raise ValidationFailed(f"A batch holds 1 to {MAX_BATCH} records.", errors=[("/records", "size")])
        report = _working(row.report)
        state = report["_state"]
        redactor = Redactor()
        checked: list[dict[str, Any]] = []
        for index, record in enumerate(records):
            checked.append(_check_record(index, record, redactor, report))
        first_bad = {b["file"]: b["first_bad_line"] for b in reversed(report["chain_breaks"])}
        for record in checked:
            if record["kind"] == "audit_record":
                _before_break(record, first_bad)
                chain.verify(record["source_id"], record["payload"], state["chains"])
        report["secrets_redacted"] += redactor.total
        identities = sorted(set().union(*(identities_of(record) for record in checked)))
        unmapped = set(report["unmapped_identities"]) | {i for i in identities if i not in row.identity_map}
        report["unmapped_identities"] = sorted(unmapped)
        if not row.dry_run:
            await self._write(principal, row, checked, report)
        else:
            # A dry run writes exactly what the import would, every check of every target included, then undoes it:
            # only its report is kept (R32.7).
            try:
                async with self._store.savepoint():
                    await self._write(principal, row, checked, report)
                    raise _DryRunUndoneError
            except _DryRunUndoneError:
                pass
        await self._store.save_report(principal.org_id, import_id, report)
        return public(report)

    async def _write(
        self, principal: Principal, row: ImportRow, checked: Sequence[dict[str, Any]], report: dict[str, Any]
    ) -> None:
        """Apply a checked batch and count each record's outcome in ``report``. A dry run's earlier batches were
        undone, so it first applies again, uncounted, the projects and initiatives they applied: the records of
        this batch then resolve them as in an import."""
        planned: list[dict[str, Any]] = report["_state"]["planned"] if row.dry_run else []
        identities = sorted(set().union(*(identities_of(record) for record in [*planned, *checked])))
        resolved = await self._identities(principal, row, identities)
        latest = await self._store.latest(principal.org_id, "devkit", sorted({r["source_id"] for r in checked}))
        now = await self._clock.now()
        cutoff = _months_before(now, await self._targets.retention_months(principal.org_id))
        batch = Batch(_imported(principal), row.id, self._targets, self._journal, resolved)
        for record in list(planned):
            try:
                async with self._store.savepoint():
                    await APPLIERS[record["kind"]](batch, record)
            except (RefusedError, DomainError):
                pass  # it applied when the dry run first met it, and was counted then
        applied: list[AppliedRecord] = []
        audit: list[tuple[dict[str, Any], bytes]] = []
        seen: dict[str, tuple[int, bytes]] = {}
        for record in checked:
            outcome = await self._apply(row, batch, record, latest, seen, applied, audit, report)
            _count(report, record["kind"], outcome)
            if outcome in ("created", "updated"):
                report["older_than_retention"] += _older(record, cutoff)
                if row.dry_run and record["kind"] in REPLAYED:
                    planned.append(record)
        if audit:
            entry_ids = await self._journal.audit_records(
                batch.principal, row.id, [audit_entry(batch, record) for record, _ in audit]
            )
            applied += [
                AppliedRecord(
                    row.org_id, record["source_id"], record["source_version"], "audit_record", entry_id, row.id, sha
                )
                for (record, sha), entry_id in zip(audit, entry_ids, strict=True)
            ]
        if applied:
            await self._store.add_records(applied)

    async def _identities(
        self, principal: Principal, row: ImportRow, identities: Sequence[str]
    ) -> Mapping[str, Identity]:
        if not identities:
            return {}
        return await self._targets.identities(_imported(principal), identities, row.identity_map)

    async def _apply(
        self,
        row: ImportRow,
        batch: Batch,
        record: dict[str, Any],
        latest: Mapping[str, Any],
        seen: dict[str, tuple[int, bytes]],
        applied: list[AppliedRecord],
        audit: list[tuple[dict[str, Any], bytes]],
        report: dict[str, Any],
    ) -> str:
        source_id, version, sha = record["source_id"], record["source_version"], content_sha256(record)
        known = seen.get(source_id) or (
            (latest[source_id].source_version, latest[source_id].content_sha256) if source_id in latest else None
        )
        if known is not None and known[1] == sha:
            return "unchanged"
        if known is not None and version <= known[0]:
            _problem(report, source_id, f"version {version} is not newer than the imported version {known[0]}")
            return "skipped"
        outcome = "updated" if known is not None else "created"
        seen[source_id] = (version, sha)
        if record["kind"] == "audit_record":
            audit.append((record, sha))
            return outcome
        try:
            async with self._store.savepoint():
                result = await APPLIERS[record["kind"]](batch, record)
        except RefusedError as refused:
            seen.pop(source_id, None)
            _problem(report, source_id, refused.message)
            return "skipped"
        except DomainError as error:
            seen.pop(source_id, None)
            _problem(report, source_id, f"refused: {error.detail}"[:300])
            return "skipped"
        for note in result.notes:
            _problem(report, source_id, note)
        if result.confirmed is not None:
            report["_state"]["lessons"]["confirmed" if result.confirmed else "unconfirmed"] += 1
        applied.append(AppliedRecord(row.org_id, source_id, version, record["kind"], result.target_id, row.id, sha))
        # A target that found nothing to change says so; otherwise this import's own record decides
        # whether the source is new to the organization.
        return "unchanged" if result.outcome == "unchanged" else outcome

    # -- complete ----------------------------------------------------------------------------------------------

    async def complete(self, principal: Principal, import_id: uuid.UUID) -> ImportRow:
        row = await self._own(principal, import_id, for_update=True)
        if row.state != "open":
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The import is no longer open.")
        report = _working(row.report)
        report["counts"].setdefault("lesson", dict.fromkeys(OUTCOMES, 0)).update(report["_state"]["lessons"])
        totals = {
            kind: sum(v for k, v in counts.items() if k in ("created", "updated"))
            for kind, counts in report["counts"].items()
        }
        finished = await self._store.finish(principal.org_id, import_id, state="completed", report=report)
        await self._journal.completed(_imported(principal), import_id, dry_run=row.dry_run, counts=totals)
        return finished


# --------------------------------------------------------------------------- helpers


def _imported(principal: Principal) -> Principal:
    return dataclasses.replace(principal, trust=TrustLevel.IMPORTED)


def _member_of(target: Mapping[str, str]) -> uuid.UUID | None:
    try:
        return decode(str(target.get("member") or ""), "mbr")
    except InvalidTypeIdError:
        return None


def _check_map(identity_map: Mapping[str, Any]) -> None:
    for identity, target in identity_map.items():
        user, at, machine = identity.partition("@")
        if not (user and at and machine) or len(identity) > 255:
            raise ValidationFailed("An identity map key is user@machine.", errors=[("/identity_map", "key")])
        if not isinstance(target, Mapping) or not isinstance(target.get("member"), str):
            raise ValidationFailed("Each identity maps to {member, device_name}.", errors=[("/identity_map", "value")])


def _breaks(breaks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The chain breaks as ``ImportCreate.chain_breaks`` allows them, in file order, then line order."""
    if len(breaks) > MAX_BREAKS:
        raise ValidationFailed(f"At most {MAX_BREAKS} chain breaks.", errors=[("/chain_breaks", "size")])
    kept: list[dict[str, Any]] = []
    for index, found in enumerate(breaks):
        pointer = f"/chain_breaks/{index}"
        file, line, kind = found.get("file"), found.get("first_bad_line"), found.get("kind")
        if not isinstance(file, str) or not AUDIT_FILE.fullmatch(file):
            raise ValidationFailed("A chain break names an audit month file.", errors=[(f"{pointer}/file", "pattern")])
        if not isinstance(line, int) or isinstance(line, bool) or line < 0:
            raise ValidationFailed(
                "A chain break's line is 0 or more.", errors=[(f"{pointer}/first_bad_line", "range")]
            )
        if kind not in BREAK_KINDS:
            raise ValidationFailed("A chain break's kind is unknown.", errors=[(f"{pointer}/kind", "unknown")])
        kept.append({"file": file, "first_bad_line": line, "kind": kind})
    return sorted(kept, key=lambda found: (found["file"], found["first_bad_line"]))


def _before_break(record: Mapping[str, Any], first_bad: Mapping[str, int]) -> None:
    """An audit record of a file with a reported break must come before the break's first bad line: the report
    and the records agree (ADR 0047). A record whose line is unknown cannot show that."""
    file = record["source_file"]
    if file not in first_bad:
        return
    line = record["payload"].get("line")
    if isinstance(line, int) and not isinstance(line, bool) and line < first_bad[file]:
        return
    raise Conflict(
        ProblemType.IMPORT_CHAIN_BROKEN,
        "An audit record lies at or after the first bad line its import reported for its file.",
        extensions={"source_id": record["source_id"], "file": file, "first_bad_line": first_bad[file]},
    )


def _working(report: Mapping[str, Any]) -> dict[str, Any]:
    working = json.loads(json.dumps(report or {}))
    base = empty_report()
    base.update(working)
    base["_state"] = {**empty_report()["_state"], **(working.get("_state") or {})}
    return base


def _problem(report: dict[str, Any], source_id: str, message: str) -> None:
    if len(report["problems"]) < MAX_PROBLEMS:
        report["problems"].append({"source_id": source_id, "message": message})


def _count(report: dict[str, Any], kind: str, outcome: str) -> None:
    counts = report["counts"].setdefault(kind, dict.fromkeys(OUTCOMES, 0))
    counts[outcome] = counts.get(outcome, 0) + 1


def _check_record(index: int, record: Mapping[str, Any], redactor: Redactor, report: dict[str, Any]) -> dict[str, Any]:
    pointer = f"/records/{index}"
    kind = record.get("kind")
    source_id = record.get("source_id")
    version = record.get("source_version")
    payload = record.get("payload")
    if kind not in KINDS:
        raise ValidationFailed("An import record has an unknown kind.", errors=[(f"{pointer}/kind", "unknown")])
    if not isinstance(source_id, str) or not source_id.startswith(PREFIXES[kind]) or len(source_id) > 300:
        raise ValidationFailed("A source id names its kind.", errors=[(f"{pointer}/source_id", "prefix")])
    if not isinstance(version, int) or isinstance(version, bool) or not 0 <= version <= 2_147_483_647:
        raise ValidationFailed("A source version is a whole number.", errors=[(f"{pointer}/source_version", "range")])
    if not isinstance(payload, Mapping):
        raise ValidationFailed("A payload is an object.", errors=[(f"{pointer}/payload", "type")])
    changelog = record.get("changelog") or []
    if not isinstance(changelog, list):
        raise ValidationFailed("A changelog is a list.", errors=[(f"{pointer}/changelog", "type")])
    report["secrets_redacted"] += markers(payload) + markers(changelog)
    if kind == "audit_record":
        # The record is checked against its hash and only its ids, hashes, action and time are kept
        # (imported.audit_record): its text is never stored, so it is not rewritten.
        clean_payload: Any = dict(payload)
    else:
        clean_payload = redactor.value(payload)
    return {
        "kind": kind,
        "source_id": source_id,
        "source_version": version,
        "source_file": str(record.get("source_file") or "")[:500],
        "source_commit": record.get("source_commit"),
        "payload": clean_payload,
        "changelog": redactor.value(changelog),
    }


def _months_before(moment: Any, months: int) -> Any:
    year, month = divmod(moment.year * 12 + moment.month - 1 - months, 12)
    return moment.replace(year=year, month=month + 1, day=min(moment.day, 28))


def _older(record: Mapping[str, Any], cutoff: Any) -> int:
    """The imported entries this record brings whose original time is before the retention cutoff."""
    times = [parse_time(entry.get("at")) for entry in record.get("changelog") or []]
    payload = record["payload"]
    if record["kind"] in ("session_line", "operation"):
        times.append(parse_time(payload.get("original_time")))
    elif record["kind"] == "audit_record":
        times.append(parse_time((payload.get("record") or {}).get("time")))
    return sum(1 for moment in times if moment is not None and moment < cutoff)
