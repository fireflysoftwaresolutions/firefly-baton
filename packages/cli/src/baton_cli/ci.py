"""``baton ci check-pr``: the pull request check (D46, ADR 0027, packaging.md "Pull request check").

The GitHub Action runs it with a service token that has the ``read`` scope only. It lists the paths the change
touches (``git diff --name-status -M <base>...<head>``, both sides of a rename), asks ``checkPaths`` about them on the
base branch, where the change lands, with ``own_branch`` set to the head branch, so claims held by a session working
on that branch count as the change's own. A fork's pull request (``--fork``) sends no ``own_branch``: its owner names
the branch, so no claim counts as its own. It never claims, renews or releases anything.

Exit 1 when baton answers ``deny`` (a path under another holder's exclusive claim in an enforce project), 0 when it
answers ``allow`` or ``warn``; the answer's text goes to the job summary (``GITHUB_STEP_SUMMARY``). When baton cannot
answer (no connection, a 5xx, or a 429 after the client's retries), or a fork's run has no token, the change is
``not checked``: it passes with ``--on-unreachable pass`` (the default) and exits 6 with ``fail``, and says so in the
summary, the log and, on GitHub, a warning or error annotation. A refused token or another 4xx, and a run without a
token outside a fork, are setup errors: exit 2.
"""

from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path
from typing import Any, cast

from baton_cli.context import FAIL_CLOSED, INVALID, CommandError, Context
from baton_cli.hook.origin import select_origin
from baton_cli.hook.secrets import device_item, read_secret
from baton_cli.registry import Commands
from baton_sdk import BatonProblemError, BatonUnavailableError
from baton_sdk.models import CheckRequest

PASSED, FAILED = 0, 1
MAX_PATHS = 10_000  # checkPaths takes at most this many paths per request
TITLE = "baton pull request check"
UNREACHABLE_TEXT = (
    "baton unreachable: the pull request was not checked against live claims. It {verdict} because on-unreachable is "
    "{rule}{again}."
)
FORK_RUN_TEXT = (
    "no baton token: GitHub passes no secrets to pull requests from forks, so this one was not checked against live "
    "claims. It {verdict} because on-unreachable is {rule}."
)
FORK_TEXT = "From a fork: no claim counts as this change's own."
NOT_SET_UP_TEXT = (
    "no baton token: pass a service token with the read scope in the action's token input, from a repository secret"
)
REFUSED_TEXT = "the token is refused: pass a service token with the read scope in the action's token input"


def register(commands: Commands) -> None:
    ci = commands.group(
        "ci",
        "checks for continuous integration, such as the pull request check of the baton GitHub Action",
        examples=(
            "baton ci check-pr --base 1a2b3c4 --head 5d6e7f8 --base-branch main --head-branch feat/pricing-chapter",
            "baton ci check-pr --base 1a2b3c4 --head 5d6e7f8 --base-branch main --head-branch draft --fork "
            "--on-unreachable fail",
        ),
    )
    check = ci.add(
        "check-pr",
        "check the paths a pull request changes against live claims (exit 1 when baton denies them)",
        check_pr,
    )
    check.add_argument("--base", required=True, metavar="<sha>", help="the commit the change starts from")
    check.add_argument("--head", required=True, metavar="<sha>", help="the change's last commit")
    check.add_argument("--base-branch", required=True, metavar="<branch>", help="the branch the change lands on")
    check.add_argument(
        "--head-branch", required=True, metavar="<branch>", help="the change's branch: its sessions' claims are its own"
    )
    check.add_argument("--source", help="the src_ id or address of the source, when the project has several")
    check.add_argument(
        "--on-unreachable",
        choices=["pass", "fail"],
        default="pass",
        help=(
            "what the check does when baton cannot answer, or when a fork's pull request has no token: pass with a "
            "warning (default), or fail (exit 6)"
        ),
    )
    check.add_argument(
        "--fork",
        action="store_true",
        help="the change comes from another repository: no claim counts as its own",
    )


def check_pr(context: Context, options: Any) -> int:
    from baton_cli.commands import place_of

    repository = context.repository()
    if repository is None:
        raise CommandError("run baton ci check-pr in a checkout of the pull request's repository", INVALID)
    if not _has_token(context):
        if not options.fork:
            raise CommandError(NOT_SET_UP_TEXT, INVALID)
        return _not_checked(context, options, FORK_RUN_TEXT, "no_token")
    paths = changed_paths(repository.root, options.base, options.head, context.environment)
    if not paths:
        return _report(context, options, "allow", "The change touches no paths.", [])
    answers: list[dict[str, Any]] = []
    try:
        with context.client() as client:
            place = place_of(client, repository, paths[0], options.source)
            if place is None:
                return _report(
                    context, options, "allow", "This repository is not coordinated by baton (no project binds it).", []
                )
            for start in range(0, len(paths), MAX_PATHS):
                body = {**place, "paths": paths[start : start + MAX_PATHS], "branch": options.base_branch}
                if not options.fork:
                    body["own_branch"] = options.head_branch
                answers.append(cast(dict[str, Any], client.check_paths(cast(CheckRequest, body))))
    except BatonUnavailableError:
        return _not_checked(context, options, UNREACHABLE_TEXT, "unreachable")
    except BatonProblemError as problem:
        if problem.status >= 500 or problem.status == 429:
            return _not_checked(context, options, UNREACHABLE_TEXT, "unreachable")
        raise CommandError(_refused(problem), INVALID) from problem
    decisions = [answer["decision"] for answer in answers]
    decision = "deny" if "deny" in decisions else ("warn" if "warn" in decisions else "allow")
    text = "\n".join(answer["text"] for answer in answers if answer.get("text"))
    results = [result for answer in answers for result in answer["results"]]
    return _report(context, options, decision, text, results)


def _has_token(context: Context) -> bool:
    """A token in ``BATON_TOKEN``, or this device's stored login for the server: a runner has only the first."""
    selection = select_origin(context.data, context.environment)
    if selection.environment_token:
        return True
    return selection.origin is not None and bool(read_secret(device_item(selection.origin), context.environment))


def _refused(problem: BatonProblemError) -> str:
    if problem.status in (401, 403):
        return f"{REFUSED_TEXT} ({problem.status} {problem.slug or problem.title})"
    detail = f": {problem.detail}" if problem.detail else ""
    return f"baton refused the check ({problem.status} {problem.title}{detail}); fix the action's inputs"


def changed_paths(root: str, base: str, head: str, environment: dict[str, str]) -> list[str]:
    """Every path the change touches, both sides of renames and copies, as NFC wire paths, in git's order."""
    found = subprocess.run(  # noqa: S603 (git from PATH with fixed arguments, no shell)
        ["git", "-C", root, "diff", "--name-status", "-M", "-z", f"{base}...{head}"],  # noqa: S607
        capture_output=True,
        env=environment,
        check=False,
    )
    if found.returncode != 0:
        reason = found.stderr.decode("utf-8", "replace").strip().splitlines()
        raise CommandError(
            f"git could not compare {base}...{head} ({reason[-1] if reason else 'no reason given'}): the checkout "
            "needs both commits; with actions/checkout, set fetch-depth: 0",
            INVALID,
        )
    fields = [field.decode("utf-8", "surrogateescape") for field in found.stdout.split(b"\0") if field]
    paths: list[str] = []
    index = 0
    while index < len(fields):
        status = fields[index]
        count = 2 if status[:1] in ("R", "C") else 1
        for path in fields[index + 1 : index + 1 + count]:
            wire = unicodedata.normalize("NFC", path)
            if wire not in paths:
                paths.append(wire)
        index += 1 + count
    return paths


def _not_checked(context: Context, options: Any, template: str, reason: str) -> int:
    """baton gave no answer: the workflow's rule decides, and the summary, the log and an annotation say so."""
    passes = options.on_unreachable == "pass"
    again = "; run the job again when baton is back" + (" to check it" if passes else "")
    text = template.format(
        verdict="passes" if passes else "fails",
        rule=options.on_unreachable,
        again=again if reason == "unreachable" else "",
    )
    lines = [f"{'⚠' if passes else '✗'} baton: not checked", text]
    data = _data(None, False, reason, options, text, [])
    context.emit(data, "\n".join(lines))
    if context.environment.get("GITHUB_ACTIONS") == "true" and not context.as_json:
        # A workflow command of fixed text: no event value, such as the branch name, ever goes in it.
        context.out.write(f"::{'warning' if passes else 'error'} title={TITLE}::{text}\n")
    _summarize(context, lines)
    return PASSED if passes else FAIL_CLOSED


def _report(context: Context, options: Any, decision: str, text: str, results: list[dict[str, Any]]) -> int:
    held = [f"- {result.get('path')}: {result['status']}" for result in results if result.get("status") != "ok"]
    lines = [f"{'✗' if decision == 'deny' else '✓'} baton: {decision}", *([text] if text else []), *held]
    if options.fork:
        lines.append(FORK_TEXT)
    context.emit(_data(decision, True, None, options, text, results), "\n".join(lines))
    _summarize(context, lines)
    return FAILED if decision == "deny" else PASSED


def _data(
    decision: str | None, checked: bool, reason: str | None, options: Any, text: str, results: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "decision": decision,
        "checked": checked,
        "reason": reason,
        "on_unreachable": options.on_unreachable,
        "fork": bool(options.fork),
        "text": text,
        "results": results,
    }


def _summarize(context: Context, lines: list[str]) -> None:
    summary = context.environment.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(f"### {TITLE}\n\n" + "\n\n".join(lines) + "\n")
