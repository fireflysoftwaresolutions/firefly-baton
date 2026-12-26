"""CI and the release run Semgrep with the ruleset `dev sec scan` runs, on the whole repository.

`p/python` lacks the two SQL rules (formatted-sql-query, sqlalchemy-execute-raw-query), so a workflow that scanned
with it ran neither rule anywhere, while `.semgrepignore` and control C-CI-04 promise both rules in CI and in
`dev sec scan`. These tests fail when a workflow's repository-wide Semgrep step loses `p/default`, its serial run,
its unlimited rule time or its failing exit, and when the reviewed revisions' step drops any rule beyond the two
reviewed SQL rules.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ["ci.yml", "release.yml"]
REVIEWED_SQL_RULES = {
    "python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query",
    "python.lang.security.audit.formatted-sql-query.formatted-sql-query",
}


def _semgrep_commands(workflow: str) -> list[list[str]]:
    """The arguments of every `semgrep scan` command in the workflow's steps, in order."""
    document = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
    commands: list[list[str]] = []
    for job in document["jobs"].values():
        for step in job.get("steps", []):
            script = step.get("run", "")
            if "semgrep scan" in script:
                words = shlex.split(script)
                commands.append(words[words.index("scan") + 1 :])
    return commands


def _values(arguments: list[str], option: str) -> list[str]:
    return [arguments[index + 1] for index, word in enumerate(arguments[:-1]) if word == option]


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_the_repository_wide_scan_runs_the_default_ruleset_serially_and_fails_on_a_finding(workflow: str) -> None:
    whole = [arguments for arguments in _semgrep_commands(workflow) if "--project-root" not in arguments]

    assert len(whole) == 1, f"{workflow}: expected one repository-wide semgrep step, found {whole}"
    arguments = whole[0]
    assert _values(arguments, "--config") == ["p/default"]
    assert _values(arguments, "--jobs") == ["1"]
    assert _values(arguments, "--timeout") == ["0"]
    assert "--error" in arguments
    assert _values(arguments, "--exclude-rule") == []


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_the_reviewed_revisions_scan_leaves_out_only_the_two_reviewed_sql_rules(workflow: str) -> None:
    rooted = [arguments for arguments in _semgrep_commands(workflow) if "--project-root" in arguments]

    assert len(rooted) == 1, f"{workflow}: expected one semgrep step of the reviewed revisions, found {rooted}"
    arguments = rooted[0]
    assert _values(arguments, "--config") == ["p/default"]
    assert _values(arguments, "--project-root") == ["packages/server/migrations/versions"]
    assert set(_values(arguments, "--exclude-rule")) == REVIEWED_SQL_RULES
    assert _values(arguments, "--jobs") == ["1"]
    assert _values(arguments, "--timeout") == ["0"]
    assert _values(arguments, "--exclude") == ["__pycache__"]
    assert arguments[-1] == "packages/server/migrations/versions", "the step scans every reviewed revision"
    assert "--error" in arguments
