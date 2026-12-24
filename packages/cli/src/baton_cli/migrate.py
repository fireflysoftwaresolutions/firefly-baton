"""``baton import devkit <path>``: bring a devkit handoff repository into baton (UC-23, R32, ADR 0015).

The importer (``baton_import``, the ``firefly-baton-devkit-import`` package, installed with the CLI's ``devkit``
extra) reads the repository and sends it in batches; this command shows what it found and the identity mapping first,
asks before it writes, and reports what baton did. ``--dry-run`` asks the server what it would do and writes nothing
(R32.7). Running it again imports only what changed (R32.5), and resumes an import the server failed part way: the
same repository and mapping open the same import.

The identities devkit gave this machine (its machine id and the hostnames it carried) map to the member running the
command without ``--map``. A shared handoff repository holds the audit trail of every machine of the team, and baton
imports a trail only for the member the map names for it: the importer leaves every other trail out, with a line
naming it and the records left out, and a break in a trail left out does not make the import exit 3.

Only the member's own open import resumes: when another member's import of the same source is open (``import-open``),
the run stops and says who holds it; its starter or an admin ends it with ``baton import abandon <imp_ id>``.
``--refuse-unverified`` makes baton refuse an audit record it cannot verify, instead of importing it marked as not
verified by baton.

Exit codes: 0 imported or dry run done; 3 imported, but devkit's audit chain broke or baton refused some records
(the report lists them), or another import is open; 2 refused, invalid, or the importer is not installed; 5 baton
unreachable or failed on its side (run it again).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from baton_cli import render, resolve
from baton_cli.context import (
    CONFLICT,
    DONE,
    INTERRUPTED,
    NOT_FOUND,
    UNREACHABLE,
    CommandError,
    Context,
    server_failure,
)
from baton_cli.installation import INSTALL_AGAIN
from baton_cli.registry import Commands
from baton_sdk import BatonProblemError

INSTALL_HINT = (
    f"baton import devkit needs the devkit importer, which every install of the release includes: {INSTALL_AGAIN}"
)


def _identity_map(client: Any, maps: list[str], known: frozenset[str]) -> dict[str, dict[str, str]]:
    """``--map ana@ana-mbp=ana@acme.example:ana-mbp`` → ``{"ana@ana-mbp": {"member": "mbr_…", "device_name": …}}``."""
    mapped: dict[str, dict[str, str]] = {}
    for entry in maps:
        identity, separator, target = entry.partition("=")
        if not separator or not identity or not target:
            raise CommandError(f"--map {entry}: write it as user@machine=<member>[:<device name>]")
        if identity not in known:
            shown = ", ".join(sorted(known)) or "none"
            raise CommandError(f"--map {entry}: the repository has no identity {identity} (it has: {shown})")
        member, _, device = target.partition(":")
        value = {"member": resolve.member_id(client, member)}
        if device:
            value["device_name"] = device
        mapped[identity] = value
    return mapped


def _plan_text(summary: Mapping[str, Any], mapped: Mapping[str, Mapping[str, str]], root: Path) -> str:
    records: Mapping[str, int] = summary["records"]
    identities = [
        [identity, "->", mapped[identity]["member"] if identity in mapped else "a placeholder member"]
        for identity in summary["identities"]
    ]
    return render.lines(
        f"{root} holds {sum(records.values())} records: {render.counts(records)}",
        f"skipped {len(summary['skipped'])} files · problems {len(summary['problems'])} · audit chain breaks "
        f"{len(summary['chain_breaks'])} · secrets redacted {summary['secrets_redacted']}",
        "identities:\n" + render.table(identities) if identities else "",
    )


_TOTALS = ("created", "updated", "unchanged")
"""The counts the report adds up over every kind: a second import of the same repository says "0 new, 0 changed"
(R32.5)."""


def _report_text(outcome: Any) -> str:
    report: Mapping[str, Any] = outcome.report
    counts = render.fields(report, "counts")
    rows = [
        [
            kind,
            *(
                f"{render.fields(counts, kind).get(key, 0)} {key}"
                for key in ("created", "updated", "unchanged", "skipped")
            ),
        ]
        for kind in sorted(counts)
    ]
    total = {key: sum(int(render.fields(counts, kind).get(key, 0) or 0) for kind in counts) for key in _TOTALS}
    lessons = render.fields(counts, "lesson")
    breaks = render.items(report, "chain_breaks")
    problems = render.items(report, "problems")
    return render.lines(
        f"{'Dry run of' if outcome.dry_run else 'Imported'} {outcome.import_id} in {outcome.batches} batches"
        + (": nothing was written." if outcome.dry_run else "."),
        f"{total['created']} new, {total['updated']} changed, {total['unchanged']} unchanged",
        render.table(rows),
        *_lesson_lines(report, lessons),
        "unmapped identities (placeholder members an admin can merge): "
        + ", ".join(render.items(report, "unmapped_identities"))
        if report.get("unmapped_identities")
        else "",
        *_secret_lines(report),
        f"entries older than the organization's retention: {report.get('older_than_retention', 0)}"
        if report.get("older_than_retention")
        else "",
        f"audit records baton could not verify: {report.get('unverified_audit_records', 0)}, imported marked as not "
        "verified (--refuse-unverified refuses them)"
        if report.get("unverified_audit_records")
        else "",
        *(f"audit chain broken in {b.get('file')} at line {b.get('first_bad_line')}" for b in breaks),
        *(_problem_line(problem) for problem in problems),
    )


def _secret_lines(report: Mapping[str, Any]) -> list[str]:
    """The redacted secrets by note or record and kind, never the value (AC-503, R32.10): where the importer redacted
    one, the value never left this machine; where baton found one, it did, so the person replaces it. A server older
    than the names, and the redactions past its 2000 names, are counted."""
    total = int(report.get("secrets_redacted") or 0)
    if not total:
        return []
    named = [cast(Mapping[str, Any], entry) for entry in render.items(report, "secrets")]
    lines = [f"secrets redacted: {total}"]
    for entry in named:
        count = int(entry.get("count") or 1)
        where = f"  {entry.get('kind')} in {entry.get('source_file')} ({entry.get('source_id')})"
        where += f", {count} times" if count > 1 else ""
        if entry.get("found_by") == "server":
            lines.append(f"{where}: baton found it and stored it redacted, but it left this machine: replace it")
        else:
            lines.append(f"{where}: redacted on this machine, never sent")
    unnamed = total - sum(int(entry.get("count") or 1) for entry in named)
    if named and unnamed > 0:
        lines.append(f"  {unnamed} more the report does not name")
    return lines


def _lesson_lines(report: Mapping[str, Any], counted: Mapping[str, Any]) -> list[str]:
    """Whom the imported lessons reach (AC-197, R32.13, D98); a server older than that answer gives the counts."""
    reach = report.get("lessons")
    if not isinstance(reach, dict):
        if not counted:
            return []
        confirmed, unconfirmed = counted.get("confirmed", 0), counted.get("unconfirmed", 0)
        return [f"lessons: {confirmed} arrive confirmed, {unconfirmed} wait for a person"]
    lessons = cast(Mapping[str, Any], reach)
    lines: list[str] = []
    confirmed = int(lessons.get("confirmed") or 0)
    if confirmed:
        audience = render.fields(lessons, "reach")
        people = int(audience.get("people") or 0)
        projects = cast(list[object], audience.get("projects") or [])
        places = "the organization" if audience.get("organization") else _names(projects)
        arrive = _plural(confirmed, "lesson arrives", "lessons arrive")
        who = f"{people} {_plural(people, 'person', 'people')}"
        lines.append(
            f"{confirmed} {arrive} confirmed: the agents of everyone in {places} ({who}) get "
            f"{_plural(confirmed, 'it', 'them')} when their work matches."
        )
    waiting = render.fields(lessons, "waiting")
    author_only, placeholder = int(waiting.get("author_only") or 0), int(waiting.get("placeholder") or 0)
    if author_only + placeholder:
        clauses: list[str] = []
        if author_only:
            clauses.append(
                f"{author_only} {_plural(author_only, 'reaches only its', 'reach only their')} author's agents "
                "until then"
            )
        if placeholder:
            clauses.append(
                f"{placeholder} {_plural(placeholder, 'belongs', 'belong')} to a placeholder and "
                f"{_plural(placeholder, 'reaches', 'reach')} no one yet"
            )
        total = author_only + placeholder
        lines.append(f"{total} {_plural(total, 'waits', 'wait')} for confirmation: {', and '.join(clauses)}.")
    return lines


def _names(names: list[object]) -> str:
    """``Payments``, ``Payments and Ledger``, ``Payments, Ledger and Billing``."""
    text = [str(name) for name in names]
    if len(text) <= 1:
        return "".join(text) or "no project"
    return ", ".join(text[:-1]) + " and " + text[-1]


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def _problem_line(problem: Mapping[str, Any]) -> str:
    """A record the import refused; a plan it imported as a draft (D393) is named as imported, with its reason."""
    message = str(problem.get("message") or "")
    if message.startswith("imported as a draft"):
        return f"{problem.get('source_id')}: {message}"
    return f"not imported: {problem.get('source_id')}: {message}"


def _confirm(context: Context, question: str) -> bool:
    stdin = sys.stdin
    if not stdin.isatty():
        raise CommandError("nothing was imported: run it on a terminal to confirm, or add --yes (or --dry-run first)")
    context.err.write(f"{question} [y/N] ")
    context.err.flush()
    return stdin.readline().strip().lower() in ("y", "yes")


def import_devkit(context: Context, options: argparse.Namespace) -> int:
    root = Path(options.path).expanduser()
    if not root.is_dir():
        raise CommandError(
            f"{options.path} is not a folder: name the devkit handoff repository, such as ~/Development/.handoff"
        )
    try:
        import baton_import
    except ImportError as error:
        raise CommandError(INSTALL_HINT) from error
    plan = baton_import.plan_import(root)
    run = _Run()
    try:
        return _import(context, options, baton_import, plan, root, run)
    except KeyboardInterrupt:  # Ctrl-C: what baton took stays, and the same command resumes the import (R3)
        context.warn(f"baton: {run.stopped()}; what baton took stays, and the same command resumes it.")
        return INTERRUPTED


# The importer names the import it opened in the path of each later request: /v1/imports/<imp_ id>/batches, :complete.
_IMPORT_PATH = re.compile(r"^/v1/imports/(imp_[0-9a-z]+)")


class _Run:
    """What one run of the importer did so far: the batches it reported, and the import it opened, which a stop or
    a refusal names, so that the person can end it with ``baton import abandon``."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.import_id: str | None = None

    def stopped(self, what: str = "the import") -> str:
        """``the import imp_… stopped after 2 batches``, without the id when no import opened."""
        batches = f"{len(self.sent)} batch{'' if len(self.sent) == 1 else 'es'}"
        return f"{what} {self.import_id + ' ' if self.import_id else ''}stopped after {batches}"

    def watching(self, client: Any) -> Any:
        """``client`` as the importer uses it, noting the import each request names."""
        return _Watched(client, self)


class _Watched:
    """The client, with ``request`` noting the import it names; every other attribute is the client's own."""

    def __init__(self, client: Any, run: _Run) -> None:
        self._client = client
        self._run = run

    def request(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        if found := _IMPORT_PATH.match(path):
            self._run.import_id = found[1]
        return self._client.request(method, path, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def _import(context: Context, options: argparse.Namespace, baton_import: Any, plan: Any, root: Path, run: _Run) -> int:
    """Map the identities, confirm, and run the importer; ``run`` collects the batches it reports and its import."""
    summary = plan.summary()
    # The names devkit gave this machine map to the member running the command, unless --map names them: the plan
    # shows the map the import sends.
    machines = baton_import.local_machines(home=_home(context), environ=context.environment)
    with context.client() as lookup:
        mapped = _identity_map(lookup, options.map, plan.identities)
        me = resolve.me(lookup) if mapped or machines else None
        others = any(value["member"] != me for value in mapped.values())
    sent = baton_import.identity_map_for(plan, mapped, me, machines)
    # A map that names another member needs an admin who signed in again: the admin token (C-MG-02, D255).
    with context.client(admin=others) as client:
        context.warn(_plan_text(summary, sent, root))
        if not options.dry_run and not options.yes and not _confirm(context, "Import it now?"):
            context.warn("Nothing was imported.")
            return DONE
        me = me or resolve.me(client)  # only this member's own open import resumes (R3)

        def progress(line: str) -> None:
            if line.startswith("batch "):
                run.sent.append(line)
            context.warn(f"  {line}")

        try:
            outcome = baton_import.run_import(
                run.watching(client),
                root,
                dry_run=options.dry_run,
                identity_map=mapped,
                progress=progress,
                plan=plan,
                refuse_unverified=options.refuse_unverified,
                member=me,
                machines=machines,
            )
        except BatonProblemError as problem:
            if problem.slug == "import-open":
                return _open_elsewhere(context, problem)
            if problem.slug == "import-chain-broken" and options.refuse_unverified and run.import_id:
                return _refused(context, problem, run, dry_run=options.dry_run)
            if problem.status < 500:
                raise
            context.emit(problem.problem, "")
            context.warn(server_failure(problem))
            context.warn(f"baton: {run.stopped()}; what baton took stays, and the same command resumes it.")
            return UNREACHABLE
    fields = {
        "import_id": outcome.import_id,
        "dry_run": outcome.dry_run,
        "state": outcome.state,
        "batches": outcome.batches,
        "report": outcome.report,
        "local": outcome.local,
    }
    context.emit(fields, _report_text(outcome))
    # The breaks of the audit trails it sent: those the report lists, and those the import could not carry. A break
    # in a trail it left out is that trail's member's to import.
    troubled = (
        outcome.report.get("chain_breaks")
        or outcome.report.get("problems")
        or outcome.local.get("chain_breaks_not_sent")
    )
    return CONFLICT if troubled else DONE


def _home(context: Context) -> Path | None:
    """The home folder of the environment the command runs in, where devkit keeps its machine record."""
    home = context.environment.get("USERPROFILE" if os.name == "nt" else "HOME")
    return Path(home) if home else None


def _refused(context: Context, problem: BatonProblemError, run: _Run, *, dry_run: bool) -> int:
    """``--refuse-unverified`` met a record baton cannot verify (D339). The import stays open, and the same command
    would resume it into the same refusal, so the person ends it by its id and imports without the flag. A stopped
    dry run needs no abandon: the importer ends it at the next run."""
    context.emit({**problem.problem, "import_id": run.import_id}, "")
    detail = (problem.detail or "an audit record cannot be verified by baton").removesuffix(".")
    context.warn(f"baton: {problem.title}: {detail} (import {run.import_id}).")
    if dry_run:
        context.warn(
            f"baton: {run.stopped('the dry run')}, and the next run ends it for you. Run the dry run without "
            "--refuse-unverified to count the audit records baton cannot verify."
        )
        return CONFLICT
    context.warn(
        f"baton: {run.stopped()} and stays open, and the same command would meet the same record. Run baton import "
        f"abandon {run.import_id} to end it, then run this command again without --refuse-unverified."
    )
    return CONFLICT


def _open_elsewhere(context: Context, problem: BatonProblemError) -> int:
    """Another import of this organization is open: say whose, and how it ends; this run changed nothing."""
    context.emit(problem.problem, "")
    open_import = problem.problem.get("open_import") or {}
    named = open_import.get("id")
    context.warn(f"baton: {problem.detail or problem.title}")
    context.warn(
        "baton: nothing was imported. It must complete first, or its starter or an admin ends it with "
        + (f"baton import abandon {named}" if named else "baton import abandon <its imp_ id>")
        + "; then run this command again."
    )
    return CONFLICT


def abandon(context: Context, options: argparse.Namespace) -> int:
    """``baton import abandon <imp_ id>``: end an open import that will not complete; what it applied stays (R1)."""
    with context.client(admin=options.admin) as client:
        try:
            ended = client.abandon_import(options.import_id)
        except BatonProblemError as problem:
            if problem.slug == "transition-not-allowed":
                context.warn(
                    f"baton: {options.import_id} already ended (completed, failed or abandoned); nothing changed."
                )
                return CONFLICT
            if problem.status == 404 and not options.admin:
                context.warn(
                    f"baton: no open import {options.import_id} that you started. An admin ends another member's "
                    f"import: baton login --admin, then baton import abandon {options.import_id} --admin"
                )
                return NOT_FOUND
            raise
    context.emit(ended, f"Abandoned {ended['id']}: what its batches applied stays, and a new import can open.")
    return DONE


def register(commands: Commands) -> None:
    group = commands.group(
        "import",
        "bring work from another tool into baton",
        examples=(
            "baton import devkit ~/Development/.handoff --dry-run",
            "baton import devkit ~/Development/.handoff --map ana@ana-mbp=me:ana-mbp "
            "--map ben@ben-xps=ben@acme.example",
            r"baton import devkit C:\Users\ana\Development\.handoff --yes",
        ),
    )
    devkit = group.add(
        "devkit",
        "import a devkit handoff repository: projects, initiatives, items, plans, session logs, lessons, policies "
        "and the audit trail, with their history",
        import_devkit,
    )
    devkit.add_argument("path", help="the handoff repository's folder")
    devkit.add_argument("--dry-run", action="store_true", help="report what would happen and write nothing")
    devkit.add_argument(
        "--map",
        action="append",
        default=[],
        metavar="user@machine=<member>[:<device>]",
        help="who a devkit identity is: me, an email or an mbr_ id, and optionally the device's name (repeat); the "
        "identities devkit gave this machine map to you without it",
    )
    devkit.add_argument("--yes", action="store_true", help="import without asking")
    devkit.add_argument(
        "--refuse-unverified",
        action="store_true",
        help="refuse devkit audit records baton cannot verify, instead of importing them marked as not verified; "
        "the import, and a dry run with this flag, stops at the first batch that holds one (a dry run without it "
        "counts them)",
    )
    ended = group.add(
        "abandon",
        "end an open import that will not complete, yours or, with --admin, another member's; what its batches "
        "applied stays, and a new import can open",
        abandon,
    )
    ended.add_argument("import_id", metavar="<imp_ id>", help="the import to end, as an import-open answer names it")
    ended.add_argument("--admin", action="store_true", help="as an admin, with the admin token (baton login --admin)")
