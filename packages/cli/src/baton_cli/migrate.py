"""``baton import devkit <path>``: bring a devkit handoff repository into baton (UC-23, R32, ADR 0015).

The importer (``baton_import``, the ``firefly-baton-devkit-import`` package, installed with the CLI's ``devkit``
extra) reads the repository and sends it in batches; this command shows what it found and the identity mapping first,
asks before it writes, and reports what baton did. ``--dry-run`` asks the server what it would do and writes nothing
(R32.7). Running it again imports only what changed (R32.5), and resumes an import the server failed part way: the
same repository and mapping open the same import.

Exit codes: 0 imported or dry run done; 3 imported, but devkit's audit chain broke or baton refused some records
(the report lists them); 2 refused, invalid, or the importer is not installed; 5 baton unreachable or failed on its
side (run it again).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from baton_cli import render, resolve
from baton_cli.context import CONFLICT, DONE, UNREACHABLE, CommandError, Context, server_failure
from baton_cli.registry import Commands
from baton_sdk import BatonProblemError

INSTALL_HINT = (
    "baton import devkit needs the devkit importer, an optional part of the CLI: install it with "
    "uv tool install 'firefly-baton-cli[devkit]' (or pip install 'firefly-baton-cli[devkit]')"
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
    lessons = render.fields(counts, "lesson")
    breaks = render.items(report, "chain_breaks")
    problems = render.items(report, "problems")
    return render.lines(
        f"{'Dry run of' if outcome.dry_run else 'Imported'} {outcome.import_id} in {outcome.batches} batches"
        + (": nothing was written." if outcome.dry_run else "."),
        render.table(rows),
        f"lessons: {lessons.get('confirmed', 0)} arrive confirmed, {lessons.get('unconfirmed', 0)} wait for a person"
        if lessons
        else "",
        "unmapped identities (placeholder members an admin can merge): "
        + ", ".join(render.items(report, "unmapped_identities"))
        if report.get("unmapped_identities")
        else "",
        f"secrets redacted: {report.get('secrets_redacted', 0)}" if report.get("secrets_redacted") else "",
        f"entries older than the organization's retention: {report.get('older_than_retention', 0)}"
        if report.get("older_than_retention")
        else "",
        *(f"audit chain broken in {b.get('file')} at line {b.get('first_bad_line')}" for b in breaks),
        *(f"not imported: {p.get('source_id')}: {p.get('message')}" for p in problems),
    )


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
    summary = plan.summary()
    with context.client() as lookup:
        mapped = _identity_map(lookup, options.map, plan.identities)
        others = any(value["member"] != resolve.me(lookup) for value in mapped.values()) if mapped else False
    # A map that names another member needs an admin who signed in again: the admin token (C-MG-02, D255).
    with context.client(admin=others) as client:
        context.warn(_plan_text(summary, mapped, root))
        if not options.dry_run and not options.yes and not _confirm(context, "Import it now?"):
            context.warn("Nothing was imported.")
            return DONE
        sent: list[str] = []

        def progress(line: str) -> None:
            if line.startswith("batch "):
                sent.append(line)
            context.warn(f"  {line}")

        try:
            outcome = baton_import.run_import(
                client, root, dry_run=options.dry_run, identity_map=mapped, progress=progress, plan=plan
            )
        except BatonProblemError as problem:
            if problem.status < 500:
                raise
            context.emit(problem.problem, "")
            context.warn(server_failure(problem))
            context.warn(
                f"baton: the import stopped after {len(sent)} batches; what baton took stays, and the same command "
                "resumes it."
            )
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
    troubled = outcome.report.get("chain_breaks") or outcome.report.get("problems") or summary["chain_breaks"]
    return CONFLICT if troubled else DONE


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
        help="who a devkit identity is: me, an email or an mbr_ id, and optionally the device's name (repeat)",
    )
    devkit.add_argument("--yes", action="store_true", help="import without asking")
