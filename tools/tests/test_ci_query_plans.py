"""CI runs the plan check of the hot queries on every pull request (ADR 0038, R53.3), and never accepts a plan.

The check needs the NFR-6 data set (``BATON_NFR6=1``), which takes minutes to load: it has a job of its own beside the
integration suite, least privilege and a timeout, and the one required check, ``ci passed``, fails when it fails.
Accepting a changed plan (``BATON_ACCEPT_PLANS=1``) is a reviewer's step on their own machine, so no workflow sets it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
CHECK = "packages/server/tests/integration/test_query_plans.py"


def workflow(name: str = "ci.yml") -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8")))


def plan_check_steps(document: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """The jobs and steps that run the plan check: its test file with ``BATON_NFR6=1``, the step's or its job's."""
    found: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for job_id, job in cast("dict[str, dict[str, Any]]", document.get("jobs") or {}).items():
        for step in cast("list[dict[str, Any]]", job.get("steps") or []):
            environment = {
                **cast("dict[str, Any]", job.get("env") or {}),
                **cast("dict[str, Any]", step.get("env") or {}),
            }
            if CHECK in str(step.get("run", "")) and str(environment.get("BATON_NFR6")) == "1":
                found.append((job_id, job, step))
    return found


def test_every_pull_request_runs_the_plan_check_in_a_job_ci_passed_requires() -> None:
    document = workflow()
    # PyYAML reads the key `on` as the boolean true
    triggers = cast("dict[str, Any]", document.get("on") or cast("dict[Any, Any]", document).get(True))
    steps = plan_check_steps(document)

    assert "pull_request" in triggers
    assert len(steps) == 1, steps
    job_id, job, _step = steps[0]
    assert "if" not in job or job["if"] == "github.event.pull_request.draft == false"
    assert job["permissions"] == {"contents": "read"}
    assert 0 < int(job["timeout-minutes"]) <= 60
    passed = document["jobs"]["ci-passed"]
    assert job_id in passed["needs"]
    assert f"${{{{ needs.{job_id}.result }}}}" in passed["steps"][0]["env"]["RESULTS"]


def test_the_plan_checks_checkout_keeps_no_token_and_its_actions_are_pinned() -> None:
    steps = plan_check_steps(workflow())
    assert steps, "no job runs the plan check"
    job_id, job, _step = steps[0]
    uses = [str(step["uses"]) for step in job["steps"] if "uses" in step]
    checkout = next(step for step in job["steps"] if str(step.get("uses", "")).startswith("actions/checkout@"))

    assert checkout["with"]["persist-credentials"] is False, job_id
    assert [use for use in uses if len(use.split("@", 1)[-1].split()[0]) != 40] == []


def test_no_workflow_accepts_a_changed_plan() -> None:
    texts = {path.name: path.read_text(encoding="utf-8") for path in sorted(WORKFLOWS.glob("*.yml"))}

    assert [name for name, text in texts.items() if "BATON_ACCEPT_PLANS" in text] == []
