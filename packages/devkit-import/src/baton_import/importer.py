"""Read a handoff repository into a local plan, and send it to the import API.

``plan_import(root)`` reads everything and touches no server: what would be sent, what is skipped and why, the
audit chain breaks, the secrets redacted and the identities to map. ``run_import(client, root, …)`` opens an import
(``createImport``, with the chain breaks it found; ``getImport`` tells a new or resumed import from a completed
one), sends the records in batches of at most 500 (``importBatch``, each with an idempotency key made of the import
and the batch's body, so a retried batch applies once), and closes it (``completeImport``), returning the
server's report. A dry run sends the same records to a dry-run import, which applies every batch as an import
would, then undoes it, and keeps only its report (R32.7).

A shared handoff repository holds the audit trail of every machine of the team, one folder each
(``audit/<user>@<machine>``), and the server imports a trail only for the member the identity map names for its
folder, refusing the whole batch otherwise. So the importer sends only the trails of the folders the map names: for
a member, their own machines; for an admin, the members the map names. The machine the import runs on maps to the
member running it without a map of their own: every name devkit gave it (``local_machines``). Every other trail is
left out with a line naming its folder and the records left out, and so is the break devkit found in it.

A run that stopped is resumed by the same command, whatever the handoff repository's commit is now (D337): when
``createImport`` answers ``import-open`` for an import this member started of the same source, the run resumes it,
and the server counts every record it already applied as unchanged: the moved commit changes every record's
``source_commit``, so each batch has a new body and a new key, and the server's content check, which leaves the
commit out, finds nothing changed. When the run maps otherwise than the import it resumes (a name the machine has
had since, a teammate's trail mapped now), the import takes this run's map first (``updateImport``, D748), so the
trails the new map names are imported. A dry run keeps nothing to resume from, so a
stopped one (one whose report shows batches) is abandoned (``abandonImport``) and a new one opened. Another
member's open import, or one of another source or of the other kind, stops the run with the server's answer, which
names who started it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

from baton_import.audit import ChainBreak
from baton_import.parsers import READERS, Context
from baton_import.records import ImportRecord, Problem, Skipped, sort_key
from baton_import.repository import HandoffRepository
from baton_import.secrets import Redactor

BATCH_SIZE = 500
# The server's limit for one batch body (C-BE-25); a batch stops short of it.
BATCH_BYTES = 7 * 1024 * 1024
# The audit files ``ImportCreate.chain_breaks`` names (a machine's month file, its day files and its held days,
# D220): exactly the contract's pattern, which a test compares; and how many breaks it takes.
AUDIT_FILE = (
    r"^audit/[^/]{1,200}/([0-9]{4}-[0-9]{2}\.jsonl|[0-9]{4}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}(\.jsonl|\.held\.json))$"
)
SENT_BREAK_FILE = re.compile(AUDIT_FILE)
MAX_CHAIN_BREAKS = 2000


@dataclass(frozen=True, slots=True)
class LocalPlan:
    source_ref: str
    source_commit: str | None
    records: tuple[ImportRecord, ...]
    skipped: tuple[Skipped, ...]
    problems: tuple[Problem, ...]
    chain_breaks: tuple[ChainBreak, ...]
    secrets: Mapping[str, int]
    identities: frozenset[str]

    def counts(self) -> dict[str, int]:
        return dict(sorted(Counter(record.kind for record in self.records).items()))

    def sent_chain_breaks(self) -> list[dict[str, Any]]:
        """The breaks ``ImportCreate.chain_breaks`` can name: those of a machine's month file, day file or held day,
        the first 2,000 of them. The server holds every batch to them, and the importer sends no record past a break
        either way; ``unsent_chain_breaks`` lists the others."""
        return [_wire(b) for b in self.chain_breaks if SENT_BREAK_FILE.fullmatch(b.file)][:MAX_CHAIN_BREAKS]

    def unsent_chain_breaks(self) -> list[dict[str, Any]]:
        """The breaks the import cannot carry: past the first 2,000, or in a file the contract does not name. No
        record past them is sent either; the local report lists them, so none is dropped silently."""
        sendable = [b for b in self.chain_breaks if SENT_BREAK_FILE.fullmatch(b.file)]
        unnamed = [b for b in self.chain_breaks if not SENT_BREAK_FILE.fullmatch(b.file)]
        return [_wire(b) for b in sendable[MAX_CHAIN_BREAKS:] + unnamed]

    def summary(self) -> dict[str, Any]:
        """The local part of the dry-run report: what the files hold, before the server says what it would do."""
        return {
            "records": self.counts(),
            "skipped": [{"file": s.file, "reason": s.reason} for s in self.skipped],
            "problems": [{"file": p.file, "message": p.message} for p in self.problems],
            "chain_breaks": [_wire(b) for b in self.chain_breaks],
            "chain_breaks_not_sent": self.unsent_chain_breaks(),
            "secrets_redacted": sum(self.secrets.values()),
            "identities": sorted(self.identities),
        }


def _wire(found: ChainBreak) -> dict[str, Any]:
    return {"file": found.file, "first_bad_line": found.first_bad_line, "kind": found.kind}


def plan_import(root: Path) -> LocalPlan:
    repo = HandoffRepository(root)
    ctx = Context(repo, Redactor())
    for reader in READERS:
        reader(ctx)
    identities: set[str] = set()
    for record in ctx.records:
        identities |= record.identities
    return LocalPlan(
        source_ref=repo.fingerprint(),
        source_commit=repo.head,
        records=tuple(sorted(ctx.records, key=sort_key)),
        skipped=tuple(ctx.skipped),
        problems=tuple(ctx.problems),
        chain_breaks=tuple(ctx.chain_breaks),
        secrets=dict(ctx.redactor.found),
        identities=frozenset(identities),
    )


# devkit's names for a machine, as its machine record (state/machine.json) keeps them: an id of ``m-`` and 8 base36
# characters, and the hostnames the machine carried before the id existed, never ``localhost`` or ``?``.
DEVKIT_MACHINE_ID = re.compile(r"m-[0-9a-z]{8}")
NOT_A_HOSTNAME = frozenset({"", "?", "localhost"})


def _json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def local_machines(home: Path | None = None, environ: Mapping[str, str] | None = None) -> list[str]:
    """Every name devkit gave the machine the import runs on, as its audit folders name it (``<user>@<machine>``): its
    machine id, then each hostname it carried, from devkit's machine record (``~/.local/state/devkit/machine.json``,
    only read). The user is devkit's ``github_user`` (its configuration: ``DEVKIT_CONFIG``, else
    ``~/.config/devkit/config.json``), else ``$USER``, as devkit names it. A machine without a record devkit accepts
    has no name: the hostname of the moment is not a name devkit published under."""
    home = Path.home() if home is None else home
    env = os.environ if environ is None else environ
    named = env.get("DEVKIT_CONFIG")
    config = _json_object(Path(named).expanduser() if named else home / ".config" / "devkit" / "config.json")
    user = str(config.get("github_user") or "") or env.get("USER", "?")
    record = _json_object(home / ".local" / "state" / "devkit" / "machine.json")
    machine_id, aliases = record.get("id"), record.get("aliases")
    if not (isinstance(machine_id, str) and DEVKIT_MACHINE_ID.fullmatch(machine_id) and isinstance(aliases, dict)):
        return []
    hostnames = sorted(str(name) for name in cast(dict[str, Any], aliases) if str(name) not in NOT_A_HOSTNAME)
    return [f"{user}@{machine_id}", *(f"{user}@{name}" for name in hostnames)]


def _trail(record: ImportRecord) -> str:
    """The folder an audit record's trail is kept in, ``<user>@<machine>``: what the server binds its chain to, which
    is not always its record's actor (records written before devkit's machine id name the hostname)."""
    return str(record.payload["chain"]).split("/", 1)[0]


def _break_trail(found: ChainBreak) -> str:
    return found.file.split("/")[1]  # audit/<user>@<machine>/...


def identity_map_for(
    plan: LocalPlan,
    identity_map: Mapping[str, Mapping[str, str]] | None,
    member: str | None,
    machines: Collection[str] | None,
) -> dict[str, dict[str, str]]:
    """The map the import sends: the caller's, and with ``member``, each name of the local machine (``machines``, else
    ``local_machines()``) that the repository holds as an audit folder or an identity, mapped to that member unless
    the caller maps it already."""
    mapped = {identity: dict(target) for identity, target in (identity_map or {}).items()}
    if member is None:
        return mapped
    held = plan.identities | {_trail(r) for r in plan.records if r.kind == "audit_record"}
    held |= {_break_trail(found) for found in plan.chain_breaks}
    for name in local_machines() if machines is None else machines:
        if name in held and name not in mapped:
            mapped[name] = {"member": member}
    return mapped


def _sendable(plan: LocalPlan, mapped: Mapping[str, Any]) -> tuple[LocalPlan, dict[str, int]]:
    """The plan with only the audit trails, and their breaks, of the folders ``mapped`` names; -> (that plan, the
    records left out of each other folder, in folder order)."""
    left_out: Counter[str] = Counter()
    for found in plan.chain_breaks:  # a trail broken at its first record leaves out its break alone
        if _break_trail(found) not in mapped:
            left_out.setdefault(_break_trail(found), 0)
    kept: list[ImportRecord] = []
    for record in plan.records:
        if record.kind == "audit_record" and _trail(record) not in mapped:
            left_out[_trail(record)] += 1
        else:
            kept.append(record)
    breaks = tuple(found for found in plan.chain_breaks if _break_trail(found) in mapped)
    return dataclasses.replace(plan, records=tuple(kept), chain_breaks=breaks), dict(sorted(left_out.items()))


def batches(
    records: Sequence[ImportRecord], size: int = BATCH_SIZE, max_bytes: int = BATCH_BYTES
) -> list[list[ImportRecord]]:
    """Consecutive batches of at most ``size`` records and about ``max_bytes`` of JSON each, in apply order."""
    out: list[list[ImportRecord]] = []
    current: list[ImportRecord] = []
    weight = 0
    for record in records:
        cost = len(repr(record.wire()).encode())
        if current and (len(current) >= size or weight + cost > max_bytes):
            out.append(current)
            current, weight = [], 0
        current.append(record)
        weight += cost
    if current:
        out.append(current)
    return out


class ImportApi(Protocol):
    """The part of ``baton_sdk.BatonClient`` the importer uses. A problem answer raises an exception that carries the
    HTTP ``status`` and the ``problem`` details, as ``baton_sdk.BatonProblemError`` does."""

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Any: ...


@dataclass
class ImportOutcome:
    import_id: str
    dry_run: bool
    report: dict[str, Any]
    local: dict[str, Any]
    batches: int = 0
    state: str = "open"
    replies: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


def _key(*parts: str) -> str:
    return "devkit-import-" + hashlib.sha256("\n".join(parts).encode()).hexdigest()[:40]


def _canonical(body: Mapping[str, Any]) -> str:
    """A request body as one text, so its key is made of exactly what the server compares a repeated key against.
    A part of the body picked by hand misses what changes it: every record carries the HEAD commit, which the next
    devkit commit moves without changing the record, and ``refuse_unverified`` changes an import's opening."""
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def _json(response: Any) -> dict[str, Any]:
    body = response.json() if hasattr(response, "json") else response
    if not isinstance(body, dict):
        raise ValueError("the import API answered with something other than a JSON object")
    return body


MAX_REOPENS = 1000


def _open_import(error: Exception) -> dict[str, Any] | None:
    """The ``open_import`` of an ``import-open`` answer, or None for any other error."""
    problem = getattr(error, "problem", None)
    if getattr(error, "status", None) != 409 or not isinstance(problem, Mapping):
        return None
    if not str(problem.get("type") or "").endswith("/import-open"):
        return None
    found = problem.get("open_import")
    return dict(found) if isinstance(found, Mapping) else {}


def _applied(report: Mapping[str, Any]) -> int:
    """How many records the import's batches counted so far."""
    counts = report.get("counts")
    if not isinstance(counts, Mapping):
        return 0
    return sum(int(n) for c in counts.values() if isinstance(c, Mapping) for n in c.values() if isinstance(n, int))


def _abandon(client: ImportApi, import_id: str) -> None:
    client.request("POST", f"/v1/imports/{import_id}:abandon", idempotency_key=_key(import_id, "abandon"))


def _open(
    client: ImportApi, create: Mapping[str, Any], key: str, say: Callable[[str], None], member: str | None = None
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Open the import, or resume the one an earlier run of the same repository opened and did not complete;
    -> (the import as opened, the import as it is now, whether it was resumed after ``import-open``).

    The key is made of the opening's body, so it is the same for every run of the same repository at the same
    commit with the same options, and a run that stopped resumes its import and a retried batch applies once. A run
    after a completed import would replay that import's answers instead of importing: when the import the key
    answers is no longer open, the next key is made of it, and a new import opens. Each key still answers one
    import, so every call stays safe to retry. When the commit moved or an option changed (``refuse_unverified``,
    the identity map), the key is new and the server answers ``import-open``: this member's import of the same
    source and kind is resumed, with the options it was opened with (``run_import`` then gives it this run's map).
    A dry run that already counted batches is abandoned, and a new one opened, since it kept nothing to go on from."""
    raced = False
    for _ in range(MAX_REOPENS):
        resumed = False
        try:
            opened = _json(client.request("POST", "/v1/imports", json=create, idempotency_key=key))
        except Exception as error:
            found = _open_import(error)
            if found is None or (not found and raced):
                raise
            if not found:
                raced = True  # it ended between the refusal and the server's look at it: open again, once
                continue
            starter = (found.get("started_by") or {}).get("id")
            mine = (
                found.get("id") is not None
                and found.get("source_ref") == create["source_ref"]
                and member in (None, starter)
            )
            if not mine:
                raise
            if found.get("dry_run") is True:
                say(f"abandoning the stopped dry run {found['id']}")
                _abandon(client, str(found["id"]))
                continue
            if create["dry_run"]:
                raise
            opened, resumed = {"id": found["id"]}, True
        current = _json(client.request("GET", f"/v1/imports/{opened['id']}"))
        if current.get("state") == "open":
            if not (current.get("dry_run") is True and _applied(current.get("report") or {})):
                return opened, current, resumed
            say(f"abandoning the stopped dry run {opened['id']}")
            _abandon(client, str(opened["id"]))
        key = _key(key, str(opened["id"]))
    raise RuntimeError(f"no import opened after {MAX_REOPENS} completed imports of this repository")


def _user_at_machine(identity: str) -> bool:
    """Whether a map key is a devkit identity, ``user@machine``, as the server checks one."""
    user, at, machine = identity.partition("@")
    return bool(user and at and machine)


def _target(entry: Mapping[str, str]) -> dict[str, str]:
    """An identity map entry as the server answers it: the member and, when it has one, the device name."""
    out = {"member": str(entry["member"])}
    if entry.get("device_name"):
        out["device_name"] = str(entry["device_name"])
    return out


def _remap(
    client: ImportApi,
    import_id: str,
    current: dict[str, Any],
    mapped: Mapping[str, Mapping[str, str]],
    say: Callable[[str], None],
) -> dict[str, Any]:
    """The resumed import with this run's identity map: it kept the map it was opened with, so when this run maps
    otherwise, the import takes this run's map whole (``updateImport``), at the version just read; -> the import as
    it is now. A server that answers no map keeps its own. An entry whose key is not ``user@machine`` (an erasure
    renamed it ``former member <n>``) is no devkit identity, so no run maps it: it goes back as the server holds it."""
    if "identity_map" not in current:
        return current
    held: Mapping[str, Any] = current["identity_map"] or {}
    renamed = {identity: target for identity, target in held.items() if not _user_at_machine(identity)}
    wanted = dict(sorted({**renamed, **{identity: _target(target) for identity, target in mapped.items()}}.items()))
    if held == wanted:
        return current
    added, dropped = len(wanted.keys() - held.keys()), len(held.keys() - wanted.keys())
    say(f"the identity map of {import_id} changes: {len(wanted)} identities, {added} added, {dropped} dropped")
    body = {"identity_map": wanted, "base_version": current["version"]}
    key = _key(import_id, "map", _canonical(body))
    return _json(client.request("PATCH", f"/v1/imports/{import_id}", json=body, idempotency_key=key))


def run_import(
    client: ImportApi,
    root: Path,
    *,
    dry_run: bool,
    identity_map: Mapping[str, Mapping[str, str]] | None = None,
    progress: Callable[[str], None] | None = None,
    plan: LocalPlan | None = None,
    refuse_unverified: bool = False,
    member: str | None = None,
    machines: Collection[str] | None = None,
) -> ImportOutcome:
    """``refuse_unverified`` asks the server to refuse any audit record it cannot verify (D339) instead of
    importing it marked as not verified by baton. ``member`` (``mbr_…``) is the member running the import: when
    given, an open import is resumed only if that member started it; without it, any open import of the same source
    the server shows this caller (its starter, or an admin) is. With ``member``, the names of the machine the import
    runs on (``machines``, by default every name devkit gave it, ``local_machines``) map to that member.

    Only the audit trails of the folders the identity map names are sent; each other one is left out, with a line
    and an entry of ``local["audit_trails_not_sent"]`` naming its folder and the records left out."""
    say = progress or (lambda _message: None)
    plan = plan or plan_import(root)
    say(f"read {len(plan.records)} records from the handoff repository")
    mapped = identity_map_for(plan, identity_map, member, machines)
    sending, left_out = _sendable(plan, mapped)
    for trail, count in left_out.items():
        say(
            f"the audit trail of {trail} is not sent ({count} record{'' if count == 1 else 's'}): the identity map "
            "names no member for it; its member's own import sends it, or an admin's that maps it"
        )
    create: dict[str, Any] = {
        "source_system": "devkit",
        "source_ref": plan.source_ref,
        "dry_run": dry_run,
        "identity_map": mapped,
    }
    if plan.source_commit:
        create["source_commit"] = plan.source_commit
    if sent := sending.sent_chain_breaks():
        create["chain_breaks"] = sent
    if refuse_unverified:
        create["refuse_unverified"] = True
    if unsent := sending.unsent_chain_breaks():
        say(
            f"{len(unsent)} chain breaks are not sent (past the first {MAX_CHAIN_BREAKS}, or in a file the import "
            "cannot name); no record past them is sent either"
        )
    key = _key(_canonical(create))
    opened, current, resumed = _open(client, create, key, say, member)
    import_id = str(opened["id"])
    if resumed:
        current = _remap(client, import_id, current, mapped, say)
    if applied := _applied(current.get("report") or {}):
        say(f"resuming {import_id} (started {current.get('created_at') or 'earlier'}, {applied} records counted)")
    local = {
        **plan.summary(),
        "chain_breaks_not_sent": unsent,
        "audit_trails_not_sent": [{"machine": trail, "records": count} for trail, count in left_out.items()],
    }
    outcome = ImportOutcome(import_id, dry_run, dict(current.get("report") or {}), local)
    groups = batches(sending.records)
    for number, group in enumerate(groups, 1):
        body = {"records": [record.wire() for record in group]}
        key = _key(import_id, _canonical(body))
        reply = _json(client.request("POST", f"/v1/imports/{import_id}/batches", json=body, idempotency_key=key))
        outcome.replies.append(reply)
        outcome.batches = number
        say(f"batch {number} of {len(groups)}: {len(group)} records")
    closed = _json(
        client.request("POST", f"/v1/imports/{import_id}:complete", idempotency_key=_key(import_id, "complete"))
    )
    outcome.report = dict(closed.get("report") or {})
    outcome.state = str(closed.get("state") or "completed")
    return outcome
