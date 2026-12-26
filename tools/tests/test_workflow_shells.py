"""No workflow step holds a PowerShell body: each calls a script of tools/ci/ in one line.

Semgrep's GitHub Actions rules (curl-eval, gha-curl-pipe-shell) read every ``run:`` body as bash. A PowerShell body
breaks that parse, and Semgrep then reports an Internal matching error and checks nothing in the whole workflow file,
while the scan step still exits 0. So a step whose shell is PowerShell, its own or its job's or the workflow's
default, runs exactly one line: ``./tools/ci/<name>.ps1`` with its arguments.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
POWERSHELL = {"powershell", "pwsh"}
_CALL = re.compile(r"^\./tools/ci/[a-z0-9_]+\.ps1(?: [^\n]*)?$")


def _shell(*levels: dict[str, Any]) -> str | None:
    """The shell of a step: its own, else its job's default, else the workflow's default."""
    for level in levels:
        defaults = cast("dict[str, Any]", level.get("defaults") or {})
        shell = level.get("shell") or cast("dict[str, Any]", defaults.get("run") or {}).get("shell")
        if shell:
            return str(shell)
    return None


def powershell_bodies(workflow: dict[str, Any]) -> list[str]:
    """The names of the steps whose PowerShell ``run:`` body is not a one-line call of a tools/ci script."""
    found: list[str] = []
    for job_id, job in cast("dict[str, dict[str, Any]]", workflow.get("jobs") or {}).items():
        for step in cast("list[dict[str, Any]]", job.get("steps") or []):
            if "run" not in step or _shell(step, job, workflow) not in POWERSHELL:
                continue
            if not _CALL.match(str(step["run"]).strip()):
                found.append(f"{job_id}: {step.get('name', step['run'][:40])}")
    return found


@pytest.mark.parametrize("path", WORKFLOWS, ids=[path.name for path in WORKFLOWS])
def test_no_workflow_step_holds_a_powershell_body(path: Path) -> None:
    workflow = cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))

    assert powershell_bodies(workflow) == []


@pytest.mark.parametrize(
    ("workflow", "found"),
    [
        (
            {"jobs": {"a": {"steps": [{"shell": "powershell", "run": "if ($x -ne 0) { exit 1 }"}]}}},
            ["a: if ($x -ne 0) { exit 1 }"],
        ),
        ({"jobs": {"a": {"defaults": {"run": {"shell": "pwsh"}}, "steps": [{"name": "n", "run": "& x"}]}}}, ["a: n"]),
        (
            {"defaults": {"run": {"shell": "pwsh"}}, "jobs": {"a": {"steps": [{"name": "n", "run": "Write-Host"}]}}},
            ["a: n"],
        ),
        ({"jobs": {"a": {"steps": [{"shell": "powershell", "run": "./tools/ci/parse_install_ps1.ps1\n"}]}}}, []),
        ({"jobs": {"a": {"steps": [{"shell": "bash", "run": "if [ -n x ]; then exit 1; fi"}]}}}, []),
    ],
    ids=["its own shell", "the job's default", "the workflow's default", "a call of a script", "bash"],
)
def test_a_powershell_body_is_found_wherever_its_shell_is_set(workflow: dict[str, Any], found: list[str]) -> None:
    assert powershell_bodies(workflow) == found
