"""The import jobs (ADR 0015 decision 2): open, apply batches of records once each, complete or abandon.

A batch is one unit. Its records are checked first: shape, the secrets the server finds in them (redacted, and
counted with the importer's own redactions), and the devkit audit chain (``chain.verify``; a record that fails
refuses the batch), each chain from the head the organization's earlier imports applied for the same member
(C-MG-04), so no import restarts a chain the organization holds with another record. An audit record is bound to
its chain: the chain it states is the one its file belongs to, and that chain's ``user@machine`` is in the identity
map, mapped to the importing member, or, in an admin's import, to the member the map names; a record that is not
refuses its batch too. Then each record is compared with the highest version
of its source id the organization applied (``import_records``): the same content is ``unchanged``, an older version
is ``skipped``, anything else is applied by its kind's applier in a savepoint and recorded, so a second import of
the same repository changes nothing (R32.5) and a refused record undoes only itself. A dry run applies its batch the
same way inside a savepoint it always rolls back, so it meets every refusal the import would, and keeps nothing but
its report (R32.7). The report's counts are per kind, with the audit records imported that baton could not verify
(D339); its private ``_state`` (each audit chain's last checked record, the chains whose head it took from the
organization, the lessons confirmed, the projects and initiatives a dry run applied, whether the import refuses
unverified audit records) is never answered.

One import is open per organization. A second ``createImport`` answers ``import-open`` naming the open one: who
started it and whether it is a dry run for everyone, its id and source for its starter and admins, so the importer
resumes its own and names anyone else's (D337). ``abandonImport`` ends an open import that will not complete.
``updateImport`` replaces an open import's identity map whole, so a resumed import maps the machines found since it
opened (D748); an identity a record this import applied names keeps the member it had then, or stays unmapped
(D635), so one machine's audit trail is never split between two members or a member and a placeholder.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import Provider, service

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_protocol.problems import ProblemType
from baton_server.integration.devkit import chain
from baton_server.integration.devkit.appliers import (
    APPLIERS,
    Batch,
    RefusedError,
    actor_of,
    audit_entry,
    identities_of,
    machine_of,
    parse_time,
)
from baton_server.integration.devkit.models import AUDIT_FILE as AUDIT_FILE_PATTERN
from baton_server.integration.devkit.ports import (
    AppliedRecord,
    Audience,
    Identity,
    ImportJournal,
    ImportRow,
    ImportStore,
    ImportTargets,
    LessonReach,
    NewImport,
)
from baton_server.integration.devkit.ports import Scope as ScopeOf
from baton_server.integration.devkit.secrets import Redactor, markers
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, DomainError, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.versions import require_version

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
# An audit file, as ``ImportCreate.chain_breaks`` names one: one machine's month is one chain across its month file,
# its day files and its held days, in the files' string order (ADR 0015 as amended, D220).
AUDIT_FILE = re.compile(AUDIT_FILE_PATTERN)
BREAK_KINDS = ("edited", "unlinked", "unreadable")
MAX_BATCH = 500
MAX_SECRETS = 2000
"""The entries ``ImportReport.secrets`` keeps: the first, in source_file, source_id, kind, found_by order."""
SIDES = ("importer", "server")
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


# The private count of the lessons applied: confirmed or not, the waiting ones by whom they reach (their author's
# agents, or no one for a placeholder's), the scopes of the confirmed ones, which the report's reach counts, and the
# ones devkit archived or retired, which reach no one and are counted apart (D444).
LESSONS: Mapping[str, Any] = {
    "confirmed": 0,
    "unconfirmed": 0,
    "author_only": 0,
    "placeholder": 0,
    "archived": 0,
    "scopes": (),
}


def empty_report() -> dict[str, Any]:
    return {
        "counts": {},
        "unmapped_identities": [],
        "secrets_redacted": 0,
        "secrets": [],
        "chain_breaks": [],
        "older_than_retention": 0,
        "unverified_audit_records": 0,
        "problems": [],
        "lessons": {
            "confirmed": 0,
            "archived": 0,
            "reach": {"people": 0, "projects": [], "organization": False},
            "waiting": {"author_only": 0, "placeholder": 0},
        },
        "_state": {
            "chains": {},
            "seeded": [],
            "lessons": {},
            "planned": [],
            "refuse_unverified": False,
            "applied_identities": [],
        },
    }


def public(report: Mapping[str, Any]) -> dict[str, Any]:
    """The report as the contract's ``ImportReport``: without the private state."""
    base = empty_report()
    base.update({key: value for key, value in report.items() if not key.startswith("_")})
    base.pop("_state", None)
    return base


def import_body(row: ImportRow) -> dict[str, Any]:
    """The contract's ``Import``, answered only to its starter and admins: its map is theirs to read."""
    return {
        "id": encode("imp", row.id),
        "source_system": row.source_system,
        "source_commit": row.source_commit,
        "dry_run": row.dry_run,
        "state": row.state,
        "report": public(row.report),
        "identity_map": identity_map_body(row.identity_map),
        "created_at": format_time(row.created_at),
        "completed_at": format_time(row.completed_at) if row.completed_at is not None else None,
        "version": row.version,
    }


def identity_map_body(identity_map: Mapping[str, Any]) -> dict[str, Any]:
    """The contract's ``ImportIdentityMap``: each identity's member and, when it has one, its device name."""
    out: dict[str, Any] = {}
    for identity, target in sorted(identity_map.items()):
        entry = {"member": str(target["member"])}
        if target.get("device_name"):
            entry["device_name"] = str(target["device_name"])
        out[identity] = entry
    return out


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

    async def _own(
        self, principal: Principal, import_id: uuid.UUID, *, for_update: bool = False, admin: bool | None = None
    ) -> ImportRow:
        """The import, for its starter, or for an admin (``admin`` narrows who counts as one); 404 for anyone
        else."""
        self._require_scope(principal)
        row = await self._store.get(principal.org_id, import_id, for_update=for_update)
        admin = principal.is_admin() if admin is None else admin
        if row is None or (row.started_by_member_id != principal.member_id and not admin):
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
        refuse_unverified: bool = False,
    ) -> ImportRow:
        """Admins import anyone's history, after a recent sign-in (the identity map in the body is the approval,
        C-MG-02); a member without admin imports their own data, every identity mapped to themself. An entry may name
        its member by handle: the import keeps the id of the person it names (``_by_id``), and every rule here and in
        each batch applies to that id. No entry names a deactivated or erased member (422 at its pointer). The chain
        breaks the importer found are the report's from the start (ADR 0047), and hold every batch to them;
        ``refuse_unverified`` makes every batch refuse an audit record baton cannot verify (D339)."""
        member_id = self._require_scope(principal)
        _check_map(identity_map)
        report = empty_report()
        report["chain_breaks"] = _breaks(chain_breaks)
        report["_state"]["refuse_unverified"] = refuse_unverified
        held = await self._by_id(principal.org_id, identity_map)
        await self._may_map(principal, held, member_id)
        await self._names_no_former(principal.org_id, held)
        try:
            row = await self._store.open(
                NewImport(principal.org_id, uuid7(), source_ref, source_commit, dry_run, held, member_id)
            )
        except Conflict as taken:
            if taken.slug is not ProblemType.IMPORT_OPEN:
                raise
            raise await self._import_open(principal, taken) from taken
        await self._store.save_report(principal.org_id, row.id, report)
        await self._journal.started(_imported(principal), row.id, dry_run=dry_run, map_sha256=map_sha256(identity_map))
        return dataclasses.replace(row, report=report)

    async def _by_id(
        self, org_id: uuid.UUID, identity_map: Mapping[str, Mapping[str, str]]
    ) -> dict[str, dict[str, str]]:
        """The map as the import keeps it: an entry that names its member by handle names instead the id of the active
        person the handle names now, so each later check and every batch meet that member even once deactivated or
        erased, when the handle names them no more (it names active people only, and an erasure renames her). A
        handle that names no active person answers 404 ``member``, as the entry's first batch would; one that two
        active people share answers 422 validation at its entry, naming each of them, and the import opens for none.
        """
        handles = {
            identity: str(target["member"]) for identity, target in identity_map.items() if _member_of(target) is None
        }
        named = await self._targets.members_named(org_id, handles) if handles else {}
        if handles.keys() - named.keys():
            raise NotFound("member")
        return {
            identity: dict(target) if identity not in handles else {**target, "member": encode("mbr", named[identity])}
            for identity, target in identity_map.items()
        }

    async def _may_map(
        self, principal: Principal, identity_map: Mapping[str, Mapping[str, str]], member_id: uuid.UUID
    ) -> None:
        """A member maps every identity to themself; mapping one to another member needs an admin with a recent
        sign-in (C-MG-02)."""
        others = [identity for identity, target in identity_map.items() if _member_of(target) != member_id]
        if others and not (principal.is_admin() and principal.stepped_up(await self._clock.now())):
            raise Forbidden(
                "Mapping identities to other members needs an admin with a recent sign-in.",
                slug=ProblemType.RECENT_SIGN_IN_REQUIRED if principal.is_admin() else None,
            )

    async def _names_no_former(
        self,
        org_id: uuid.UUID,
        identity_map: Mapping[str, Mapping[str, str]],
        current: Mapping[str, Any] | None = None,
    ) -> None:
        """No entry the map adds or changes names a deactivated or erased member, so an erased person's identity is
        never stored again; an entry kept as the ``current`` map holds it stays, an erasure's renamed one included."""
        changed = {
            identity: member
            for identity, target in identity_map.items()
            if not _kept(identity, target, current) and (member := _member_of(target)) is not None
        }
        if not changed:
            return
        people = await self._targets.people_named(org_id, set(changed.values()))
        former = [identity for identity, member in changed.items() if member in people and people[member].former]
        if former:
            raise ValidationFailed(
                "A changed entry of the identity map names a member who is deactivated or erased.",
                errors=[(f"/identity_map/{_token(identity)}", "former member") for identity in sorted(former)],
            )

    async def _import_open(self, principal: Principal, taken: Conflict) -> Conflict:
        """``import-open`` with ``open_import``: everyone learns who started it and whether it is a dry run; only its
        starter and admins learn its id and source."""
        row = await self._store.open_import(principal.org_id)
        if row is None:  # it ended since: the refusal stands, and the next try opens
            return taken
        person = await self._targets.person(principal.org_id, row.started_by_member_id)
        name = sanitize_inline(person.display_name) if person is not None and person.display_name.strip() else ""
        started_by: dict[str, Any] = {"id": encode("mbr", row.started_by_member_id), "display_name": name}
        if person is not None and person.former:
            started_by["former"] = True
        mine = row.started_by_member_id == principal.member_id or principal.is_admin()
        kind = "dry run" if row.dry_run else "import"
        who = "Your" if row.started_by_member_id == principal.member_id else f"{name or 'A member'}'s"
        return Conflict(
            ProblemType.IMPORT_OPEN,
            f"{who} {kind} is open in this organization; the member who started it or an admin can end it.",
            extensions={
                "open_import": {
                    "id": encode("imp", row.id) if mine else None,
                    "source_ref": row.source_ref if mine else None,
                    "dry_run": row.dry_run,
                    "started_by": started_by,
                }
            },
        )

    async def get(self, principal: Principal, import_id: uuid.UUID) -> ImportRow:
        return await self._own(principal, import_id)

    async def page(self, principal: Principal, request: PageRequest) -> Page[ImportRow]:
        member_id = self._require_scope(principal)
        return await self._store.page(principal.org_id, request, started_by=None if principal.is_admin() else member_id)

    # -- the identity map ----------------------------------------------------------------------------------------

    async def update_map(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        identity_map: Mapping[str, Mapping[str, str]],
        *,
        based_on: int | None,
    ) -> ImportRow:
        """updateImport (D748): the open import's map, replaced whole under createImport's rules, at the version the
        caller read. Its starter changes it with any token of theirs; another member's import only an admin with the
        admin token and a recent sign-in, as for abandonImport. Batches applied before keep what they applied; an
        identity a record they applied names keeps the member it had then, or stays unmapped (422 at its pointer); an
        entry that changes names no deactivated or erased member (422 at its pointer). Journaled
        ``import.map_changed`` with the new map's digest and what it adds, removes and remaps."""
        member_id = self._require_scope(principal)
        admin = principal.is_admin() and principal.stepped_up(await self._clock.now())
        row = await self._own(principal, import_id, for_update=True, admin=admin)
        if row.state != "open":
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The import is no longer open.")
        require_version(row.version, based_on, representation=import_body(row))
        _check_map(identity_map, row.identity_map)
        await self._may_map(principal, identity_map, member_id)
        _keeps_applied(row, identity_map)
        await self._names_no_former(principal.org_id, identity_map, row.identity_map)
        changed = await self._store.replace_map(principal.org_id, import_id, dict(identity_map))
        added, removed, remapped = _map_changes(row.identity_map, identity_map)
        await self._journal.map_changed(
            _imported(principal),
            import_id,
            dry_run=row.dry_run,
            map_sha256=map_sha256(identity_map),
            added=added,
            removed=removed,
            remapped=remapped,
        )
        return changed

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
        found: Counter[tuple[str, str, str, str]] = Counter()
        checked: list[dict[str, Any]] = []
        for index, record in enumerate(records):
            checked.append(_check_record(index, record, found))
        _name_secrets(report, found)
        for record in checked:
            if record["kind"] == "audit_record":
                _bound_to_file(record)
                _mapped(record, row.identity_map)
        identities = sorted(set().union(*(identities_of(record) for record in checked)))
        unmapped = set(report["unmapped_identities"]) | {i for i in identities if i not in row.identity_map}
        report["unmapped_identities"] = sorted(unmapped)
        await self._maps_no_former(principal.org_id, row.identity_map, report)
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

    async def _maps_no_former(
        self, org_id: uuid.UUID, identity_map: Mapping[str, Mapping[str, str]], report: Mapping[str, Any]
    ) -> None:
        """A batch resolves every user@machine entry of the import's map, so a member deactivated or erased since
        the mapping stops the import at this batch, at the entry's pointer: the batch applies nothing, and what the
        import's earlier batches applied stays and is counted in the detail."""
        mapped = {
            identity: member
            for identity, target in identity_map.items()
            if _is_key(identity) and (member := _member_of(target)) is not None
        }
        if not mapped:
            return
        people = await self._targets.people_named(org_id, set(mapped.values()))
        former = sorted(identity for identity, member in mapped.items() if member in people and people[member].former)
        if former:
            applied = sum(
                count
                for counts in report["counts"].values()
                for outcome, count in counts.items()
                if outcome in ("created", "updated")
            )
            raise ValidationFailed(
                "The identity map names a member who was deactivated or erased after the mapping, so this batch "
                f"applies nothing; the {applied} records this import applied stay. Map the identity to an active "
                "member, reactivate the member, or abandon the import.",
                errors=[(f"/identity_map/{_token(identity)}", "former member") for identity in former],
            )

    async def _check_chains(
        self,
        principal: Principal,
        checked: Sequence[dict[str, Any]],
        resolved: Mapping[str, Identity],
        report: dict[str, Any],
    ) -> None:
        """Check the batch's audit records against their chains (``chain.verify``), each chain from the head the
        organization holds of it for the member its machine maps to. A member imports only the chains of the
        machines mapped to themself; an admin imports a chain for the member the identity map names, and is the
        actor of its journal entries. Each record keeps what the check found (``_verified``)."""
        audit = [record for record in checked if record["kind"] == "audit_record"]
        if not audit:
            return
        state = report["_state"]
        keys: list[str] = []
        for record in audit:
            owner = resolved[machine_of(record)].member_id
            if not principal.is_admin() and owner != principal.member_id:
                raise _unbound(
                    record,
                    "the machine it comes from maps to another member, and only an admin imports another member's "
                    "audit trail",
                )
            keys.append(_head_key(owner, record["payload"]["chain"]))
        await self._held_heads(principal.org_id, state, keys)
        first_bad = _first_breaks(report["chain_breaks"])
        audit_ids = sorted({record["source_id"] for record in audit})
        applied = (await self._store.latest(principal.org_id, "devkit", audit_ids)).keys()
        for record, key in zip(audit, keys, strict=True):
            _before_break(record, first_bad)
            name = record["payload"]["chain"]
            heads = {name: state["chains"][key]} if key in state["chains"] else {}
            verified = chain.verify(
                record["source_id"], record["payload"], heads, source_file=record["source_file"], applied=applied
            )
            state["chains"][key] = heads[name]
            if state.get("refuse_unverified") and not verified.behind and not verified.verified:
                raise Conflict(
                    ProblemType.IMPORT_CHAIN_BROKEN,
                    "An audit record cannot be verified by baton, and this import refuses unverified records.",
                    extensions={
                        "source_id": record["source_id"],
                        "chain": verified.chain,
                        "position": verified.position,
                    },
                )
            record["_verified"] = verified

    async def _held_heads(self, org_id: uuid.UUID, state: dict[str, Any], keys: Sequence[str]) -> None:
        """Start each audit chain of the batch this import has not met yet from the organization's head of it for
        the same member, when that is further than the import's own (C-MG-04): a record at a position the
        organization holds must then be the one it applied (D350), and the record after the head must seal to it.
        The heads are kept per member, so a copy of a machine's chain someone mapped to themself never stands in for
        the chain of the member it belongs to. One open import at a time, and a dry run applies nothing, so the
        heads do not move while the import is open: each chain is read once."""
        seeded: list[str] = state["seeded"]
        unseen = sorted(set(keys) - set(seeded))
        if not unseen:
            return
        held = await self._store.chain_heads(org_id, unseen)
        for key in unseen:
            found, own = held.get(key), state["chains"].get(key)
            if found is not None and (own is None or found[0] > own[0]):
                state["chains"][key] = [found[0], found[1]]
        state["seeded"] = sorted({*seeded, *unseen})

    async def _write(
        self, principal: Principal, row: ImportRow, checked: Sequence[dict[str, Any]], report: dict[str, Any]
    ) -> None:
        """Check the batch's audit chains, then apply the batch and count each record's outcome in ``report``. A
        dry run's earlier batches were undone, so it first applies again, uncounted, the projects and initiatives
        they applied: the records of this batch then resolve them as in an import."""
        planned: list[dict[str, Any]] = report["_state"]["planned"] if row.dry_run else []
        machines = {machine_of(record) for record in checked if record["kind"] == "audit_record"}
        identities = sorted(machines.union(*(identities_of(record) for record in [*planned, *checked])))
        resolved = await self._identities(principal, row, identities)
        await self._check_chains(principal, checked, resolved, report)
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
        named: set[str] = set()
        for record in checked:
            outcome = await self._apply(row, batch, record, latest, seen, applied, audit, report)
            _count(report, record["kind"], outcome)
            if outcome in ("created", "updated"):
                named |= _named(record)
                report["older_than_retention"] += _older(record, cutoff)
                if row.dry_run and record["kind"] in REPLAYED:
                    planned.append(record)
        if audit:
            entry_ids = await self._journal.audit_records(
                batch.principal, row.id, [audit_entry(batch, record) for record, _ in audit]
            )
            report["unverified_audit_records"] += sum(1 for record, _ in audit if not record["_verified"].verified)
            _other_actors(report, [record for record, _ in audit])
            applied += [
                AppliedRecord(
                    row.org_id, record["source_id"], record["source_version"], "audit_record", entry_id, row.id, sha
                )
                for (record, sha), entry_id in zip(audit, entry_ids, strict=True)
            ]
        if applied:
            await self._store.add_records(applied)
        state = report["_state"]
        state["applied_identities"] = sorted(named.union(state.get("applied_identities") or ()))
        await self._reach(batch.principal, report)

    async def _reach(self, principal: Principal, report: dict[str, Any]) -> None:
        """The report's ``lessons``, counted now (R32.13, D98): whom the confirmed lessons reach, and the waiting ones
        by whom they reach until a person confirms them. A dry run counts it in its batch, before the batch is
        undone, so the projects it would create are counted too."""
        lessons = _lesson_state(report)
        scopes = [_scope_of(key) for key in lessons["scopes"]]
        audience = await self._targets.lesson_audience(principal, scopes) if scopes else Audience(0, ())
        report["lessons"] = {
            "confirmed": lessons["confirmed"],
            "archived": lessons["archived"],
            "reach": {
                "people": audience.people,
                "projects": list(audience.projects),
                "organization": audience.organization,
            },
            "waiting": {"author_only": lessons["author_only"], "placeholder": lessons["placeholder"]},
        }

    async def _identities(
        self, principal: Principal, row: ImportRow, identities: Sequence[str]
    ) -> Mapping[str, Identity]:
        if not identities:
            return {}
        # Only an erasure writes a key that is not user@machine: its member is erased, its records were applied
        # before, and no record names it, so a batch resolves it no more.
        identity_map = {identity: target for identity, target in row.identity_map.items() if _is_key(identity)}
        return await self._targets.identities(_imported(principal), identities, identity_map)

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
        verified = record.get("_verified")
        if isinstance(verified, chain.Verified) and verified.behind:
            return "unchanged"  # re-sent behind its chain's head, and already applied there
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
            _count_lesson(report, result.confirmed, result.reach)
        applied.append(AppliedRecord(row.org_id, source_id, version, record["kind"], result.target_id, row.id, sha))
        # A target that found nothing to change says so; otherwise this import's own record decides
        # whether the source is new to the organization.
        return "unchanged" if result.outcome == "unchanged" else outcome

    # -- complete ----------------------------------------------------------------------------------------------

    async def complete(self, principal: Principal, import_id: uuid.UUID) -> ImportRow:
        return await self._end(principal, import_id, "completed")

    async def abandon(self, principal: Principal, import_id: uuid.UUID) -> ImportRow:
        """End an open import that will not complete (D337): its report stays, and so does what its batches
        applied; the organization may open another. Its starter ends it with any token of theirs; another member's
        import only an admin with the admin token and a recent sign-in, as for mapping identities to other members
        (D370, D255); anyone else, an admin's device token included, gets 404."""
        admin = principal.is_admin() and principal.stepped_up(await self._clock.now())
        return await self._end(principal, import_id, "abandoned", admin=admin)

    async def _end(
        self, principal: Principal, import_id: uuid.UUID, state: str, *, admin: bool | None = None
    ) -> ImportRow:
        row = await self._own(principal, import_id, for_update=True, admin=admin)
        if row.state != "open":
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "The import is no longer open.")
        report = _working(row.report)
        lessons = _lesson_state(report)
        if not row.dry_run:
            await self._reach(_imported(principal), report)
        report["counts"].setdefault("lesson", dict.fromkeys(OUTCOMES, 0)).update(
            confirmed=lessons["confirmed"], unconfirmed=lessons["unconfirmed"]
        )
        totals = {
            kind: sum(v for k, v in counts.items() if k in ("created", "updated"))
            for kind, counts in report["counts"].items()
        }
        finished = await self._store.finish(principal.org_id, import_id, state=state, report=report)
        await self._journal.ended(
            _imported(principal),
            import_id,
            state=state,
            dry_run=row.dry_run,
            counts=totals,
            unverified=int(report["unverified_audit_records"]),
        )
        return finished


# --------------------------------------------------------------------------- helpers


def _imported(principal: Principal) -> Principal:
    return dataclasses.replace(principal, trust=TrustLevel.IMPORTED)


def _member_of(target: Mapping[str, str]) -> uuid.UUID | None:
    try:
        return decode(str(target.get("member") or ""), "mbr")
    except InvalidTypeIdError:
        return None


def _check_map(identity_map: Mapping[str, Any], current: Mapping[str, Any] | None = None) -> None:
    """createImport's map rules; for updateImport, an entry the ``current`` map holds with the same target passes
    whatever its key, since an erasure renamed it ``former member <n>`` there and the map must carry it back."""
    for identity, target in identity_map.items():
        if not _kept(identity, target, current) and not _is_key(identity):
            raise ValidationFailed("An identity map key is user@machine.", errors=[("/identity_map", "key")])
        if not isinstance(target, Mapping) or not isinstance(target.get("member"), str):
            raise ValidationFailed("Each identity maps to {member, device_name}.", errors=[("/identity_map", "value")])


def _is_key(identity: str) -> bool:
    """A key a map may add: ``user@machine``, at most 255 characters."""
    user, at, machine = identity.partition("@")
    return bool(user and at and machine) and len(identity) <= 255


def _kept(identity: str, target: Any, current: Mapping[str, Any] | None) -> bool:
    """The entry is as the import's ``current`` map holds it (updateImport; createImport has none)."""
    return current is not None and identity in current and current[identity] == target


def _named(record: Mapping[str, Any]) -> set[str]:
    """The identities an applied record names: its people, and for an audit record the machine whose trail it is."""
    found = identities_of(record)
    if record["kind"] == "audit_record":
        found.add(machine_of(record))
    return found


def _keeps_applied(row: ImportRow, identity_map: Mapping[str, Mapping[str, str]]) -> None:
    """An identity a record this import applied names keeps the member the map gave it then, or stays unmapped if
    it was (a placeholder's records stay the placeholder's): one machine's audit trail is one member's (D635)."""
    applied = (row.report.get("_state") or {}).get("applied_identities") or ()
    moved = [
        identity
        for identity in applied
        if _target_member(row.identity_map.get(identity)) != _target_member(identity_map.get(identity))
    ]
    if moved:
        raise ValidationFailed(
            "Records this import applied name these identities: each keeps the member it had then, or stays unmapped.",
            errors=[(f"/identity_map/{_token(identity)}", "applied") for identity in moved],
        )


def _token(key: str) -> str:
    """A map key as one JSON pointer token (RFC 6901)."""
    return key.replace("~", "~0").replace("/", "~1")


def _target_member(target: Mapping[str, str] | None) -> str | None:
    return str(target["member"]) if target is not None else None


def _device_name(target: Mapping[str, str]) -> str | None:
    return target.get("device_name") or None


def _map_changes(old: Mapping[str, Mapping[str, str]], new: Mapping[str, Mapping[str, str]]) -> tuple[int, int, int]:
    """(added, removed, remapped): the identities the new map adds, drops, or maps to another member or device
    name."""
    kept = old.keys() & new.keys()
    remapped = sum(
        1
        for identity in kept
        if (_target_member(old[identity]), _device_name(old[identity]))
        != (_target_member(new[identity]), _device_name(new[identity]))
    )
    return len(new.keys() - old.keys()), len(old.keys() - new.keys()), remapped


def _breaks(breaks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The chain breaks as ``ImportCreate.chain_breaks`` allows them, in file order, then line order."""
    if len(breaks) > MAX_BREAKS:
        raise ValidationFailed(f"At most {MAX_BREAKS} chain breaks.", errors=[("/chain_breaks", "size")])
    kept: list[dict[str, Any]] = []
    for index, found in enumerate(breaks):
        pointer = f"/chain_breaks/{index}"
        file, line, kind = found.get("file"), found.get("first_bad_line"), found.get("kind")
        if not isinstance(file, str) or not AUDIT_FILE.fullmatch(file):
            raise ValidationFailed(
                "A chain break names an audit month file, day file or held day.",
                errors=[(f"{pointer}/file", "pattern")],
            )
        if not isinstance(line, int) or isinstance(line, bool) or line < 0:
            raise ValidationFailed(
                "A chain break's line is 0 or more.", errors=[(f"{pointer}/first_bad_line", "range")]
            )
        if kind not in BREAK_KINDS:
            raise ValidationFailed("A chain break's kind is unknown.", errors=[(f"{pointer}/kind", "unknown")])
        kept.append({"file": file, "first_bad_line": line, "kind": kind})
    return sorted(kept, key=lambda found: (found["file"], found["first_bad_line"]))


def _chain_of(file: str) -> str | None:
    """The chain an audit file belongs to, ``<user>@<machine>/<YYYY-MM>`` as the importer names it; None for a file
    that is not an audit file."""
    if not AUDIT_FILE.fullmatch(file):
        return None
    _, machine, month = file.split("/")[:3]
    return f"{machine}/{month[:7]}"


def _first_breaks(breaks: Sequence[Mapping[str, Any]]) -> dict[str, tuple[str, int]]:
    """Each chain's first break, as (file, first bad line): the report keeps the breaks in file, then line order."""
    first: dict[str, tuple[str, int]] = {}
    for found in breaks:
        chain = _chain_of(found["file"])
        if chain is not None:
            first.setdefault(chain, (found["file"], found["first_bad_line"]))
    return first


def _position(record: Mapping[str, Any]) -> int:
    position = record["payload"].get("position")
    return position if isinstance(position, int) and not isinstance(position, bool) else 0


def _unbound(record: Mapping[str, Any], why: str) -> Conflict:
    stated = record["payload"].get("chain")
    return Conflict(
        ProblemType.IMPORT_CHAIN_BROKEN,
        f"An audit record is not bound to its chain: {why}.",
        extensions={"source_id": record["source_id"], "chain": str(stated), "position": _position(record)},
    )


def _bound_to_file(record: Mapping[str, Any]) -> None:
    """The chain an audit record states is the one its file belongs to: the importer names no chain of its own."""
    expected = _chain_of(record["source_file"])
    if expected is None:
        raise _unbound(record, "its file is not an audit file of a machine's month")
    if record["payload"].get("chain") != expected:
        raise _unbound(record, f"it states another chain than {expected}, the one its file belongs to")


def _mapped(record: Mapping[str, Any], identity_map: Mapping[str, Any]) -> None:
    """The machine an audit record comes from is mapped to a member: the member importing their own history, or
    the one an admin's identity map names."""
    if machine_of(record) not in identity_map:
        raise _unbound(
            record,
            "the machine it comes from is not in the identity map; map it to the member whose audit trail it is",
        )


def _head_key(member_id: uuid.UUID, chain_name: str) -> str:
    """Where the report's private state keeps a chain's head: per member, then chain."""
    return f"{encode('mbr', member_id)}/{chain_name}"


def _before_break(record: Mapping[str, Any], first_bad: Mapping[str, tuple[str, int]]) -> None:
    """An audit record of a chain with a reported break must come before it: in an earlier file of the chain, or in
    the break's file before its first bad line (ADR 0047, D220). A record whose line is unknown cannot show that.
    Its chain is the one its file belongs to (``_bound_to_file``)."""
    file = record["source_file"]
    broken = first_bad.get(str(record["payload"]["chain"]))
    if broken is None:
        return
    bad_file, bad_line = broken
    line = record["payload"].get("line")
    if file < bad_file:
        return
    if file == bad_file and isinstance(line, int) and not isinstance(line, bool) and line < bad_line:
        return
    raise Conflict(
        ProblemType.IMPORT_CHAIN_BROKEN,
        "An audit record lies past the first break its import reported for its chain.",
        extensions={"source_id": record["source_id"], "file": bad_file, "first_bad_line": bad_line},
    )


def _working(report: Mapping[str, Any]) -> dict[str, Any]:
    working = json.loads(json.dumps(report or {}))
    base = empty_report()
    base.update(working)
    base["_state"] = {**empty_report()["_state"], **(working.get("_state") or {})}
    return base


def _lesson_state(report: dict[str, Any]) -> dict[str, Any]:
    """The report's private lesson count, with every key, also of a report an earlier server version saved."""
    lessons: dict[str, Any] = report["_state"].setdefault("lessons", {})
    for key, value in LESSONS.items():
        lessons.setdefault(key, list(value) if isinstance(value, tuple) else value)
    return lessons


def _count_lesson(report: dict[str, Any], confirmed: bool, reach: LessonReach | None) -> None:
    lessons = _lesson_state(report)
    lessons["confirmed" if confirmed else "unconfirmed"] += 1
    if reach is None:
        return
    if reach.archived:
        lessons["archived"] += 1
        return
    if not confirmed:
        lessons["placeholder" if reach.placeholder else "author_only"] += 1
        return
    key = (
        ["project", str(reach.scope.project_id)]
        if reach.scope.project_id
        else ["initiative", str(reach.scope.initiative_id)]
        if reach.scope.initiative_id
        else ["organization", ""]
    )
    if key not in lessons["scopes"]:
        lessons["scopes"].append(key)


def _scope_of(key: Sequence[str]) -> ScopeOf:
    kind, value = key
    if kind == "project":
        return ScopeOf(project_id=uuid.UUID(value))
    if kind == "initiative":
        return ScopeOf(initiative_id=uuid.UUID(value))
    return ScopeOf()


def _problem(report: dict[str, Any], source_id: str, message: str) -> None:
    if len(report["problems"]) < MAX_PROBLEMS:
        report["problems"].append({"source_id": source_id, "message": message})


def _other_actors(report: dict[str, Any], records: Sequence[Mapping[str, Any]]) -> None:
    """One problem line per chain whose imported records name an actor other than the chain's machine, with their
    count over the whole import, kept on the chain's first such record. Each is imported as its machine's member's
    (``audit_entry``): the line tells the importer that the records' own actors were not taken."""
    kept: dict[str, dict[str, Any]] = report["_state"].setdefault("other_actors", {})
    for record in records:
        actor, machine = actor_of(record), machine_of(record)
        if actor is None or actor == machine:
            continue
        name = str(record["payload"]["chain"])
        if name not in kept:
            line = len(report["problems"]) if len(report["problems"]) < MAX_PROBLEMS else None
            if line is not None:
                report["problems"].append({"source_id": record["source_id"], "message": ""})
            kept[name] = {"count": 0, "line": line}
        kept[name]["count"] += 1
    for name, found in kept.items():
        if found["line"] is not None:
            report["problems"][found["line"]]["message"] = _other_actors_line(name, found["count"])


def _other_actors_line(name: str, count: int) -> str:
    machine = name.split("/", 1)[0]
    if count == 1:
        return (
            f"1 audit record of the chain {name} names an actor other than its machine {machine}; "
            "it is imported as the audit trail of the member that machine maps to"
        )
    return (
        f"{count} audit records of the chain {name} name an actor other than its machine {machine}; "
        "they are imported as the audit trail of the member that machine maps to"
    )


def _count(report: dict[str, Any], kind: str, outcome: str) -> None:
    counts = report["counts"].setdefault(kind, dict.fromkeys(OUTCOMES, 0))
    counts[outcome] = counts.get(outcome, 0) + 1


def _check_record(index: int, record: Mapping[str, Any], found: Counter[tuple[str, str, str, str]]) -> dict[str, Any]:
    """``record`` checked and redacted; its secrets added to ``found`` by source_file, source_id, rule and the side
    that found them, an audit record's never: its text is never stored."""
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
    source_file = str(record.get("source_file") or "")[:500]
    redactor = Redactor()
    if kind == "audit_record":
        # The record is checked against its hash and only its ids, hashes, action and time are kept
        # (imported.audit_record): its text is never stored, so it is not rewritten, and it counts no secret.
        clean_payload: Any = dict(payload)
        clean_changelog = Redactor().value(changelog)
    else:
        for rule, count in markers(changelog, markers(payload)).items():
            found[(source_file, source_id, rule, "importer")] += count
        clean_payload = redactor.value(payload)
        clean_changelog = redactor.value(changelog)
        for rule, count in redactor.found.items():
            found[(source_file, source_id, rule, "server")] += count
    return {
        "kind": kind,
        "source_id": source_id,
        "source_version": version,
        "source_file": source_file,
        "source_commit": record.get("source_commit"),
        "payload": clean_payload,
        "changelog": clean_changelog,
    }


def _name_secrets(report: dict[str, Any], found: Mapping[tuple[str, str, str, str], int]) -> None:
    """Add a batch's secrets to the report: ``secrets_redacted`` counts every one, and ``secrets`` keeps the first
    ``MAX_SECRETS`` entries, one per source_file, source_id, rule and side, in that order. An entry left out never
    comes back with part of its count: the entries kept always sort before it."""
    report["secrets_redacted"] += sum(found.values())
    entries = Counter[tuple[str, str, str, str]]()
    for entry in report["secrets"]:
        entries[(entry["source_file"], entry["source_id"], entry["kind"], entry["found_by"])] += entry["count"]
    entries.update(found)
    kept = sorted(entries, key=lambda key: (key[0], key[1], key[2], SIDES.index(key[3])))[:MAX_SECRETS]
    fields = ("source_file", "source_id", "kind", "found_by")
    report["secrets"] = [{**dict(zip(fields, key, strict=True)), "count": entries[key]} for key in kept]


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
