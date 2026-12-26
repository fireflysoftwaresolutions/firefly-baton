"""The Prometheus rules in ``deploy/observability/prometheus/baton-alerts.yaml`` (ADR 0037, NFR-14): each detection
of the failure catalog that has a metric has its alert, and so do the scheduled jobs; every expression uses only
metrics the server registers; and each alert links to a runbook whose Detection section names the alert and its
metric. The per-replica job rule selects exactly the jobs that run on every replica, and the scheduled-job runbook
says what falls behind for each of the server's jobs. promtool's own tests of the expressions are in
``tools/tests/test_alert_rules_promtool.py``."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from baton_server.shared.jobs_command import scanned_jobs
from baton_server.shared.observability.metrics import METRICS

ROOT = Path(__file__).resolve().parents[5]
RULES = ROOT / "deploy/observability/prometheus/baton-alerts.yaml"

CATALOG = {
    "BatonListenConnectionDown": ("baton_live_listen_down_seconds", None, "listen-connection-lost.md"),
    "BatonClaimExpiryLag": ("baton_claim_expiry_lag_seconds", "1m", "sweeper-stopped.md"),
    "BatonCheckpointWriteFailures": ("baton_checkpoint_write_failures_total", None, "checkpoint-sink-unreachable.md"),
    "BatonCheckpointsStale": ("baton_checkpoint_stale_chains", "10m", "checkpoint-sink-unreachable.md"),
    "BatonJournalVerificationFailed": (
        "baton_journal_verification_failures_total",
        None,
        "journal-verification-failed.md",
    ),
    "BatonBreakerOpen": ("baton_breaker_open", "1m", "identity-provider-down.md"),
    "BatonSignInAttemptsNearCap": ("baton_sign_in_attempts_held", "5m", "sign-in-attempts-fill-up.md"),
    "BatonSignInStartsRateLimited": (
        "baton_sign_in_starts_rate_limited_total",
        "5m",
        "sign-in-attempts-fill-up.md",
    ),
    "BatonScheduledJobStale": ("baton_job_last_success_timestamp_seconds", None, "scheduled-job-stopped.md"),
    "BatonScheduledJobStaleOnReplica": ("baton_job_last_success_timestamp_seconds", None, "scheduled-job-stopped.md"),
    "BatonClaimChecksSlow": ("baton_claim_check_duration_seconds", "5m", "claim-checks-slow.md"),
}
"""Each alert: the metric its expression reads, how long it must hold (``for``), and its runbook."""

METRIC_NAME = re.compile(r"\bbaton_[a-z0-9_]+\b")
JOB_SELECTOR = re.compile(r"scheduled_job=~`([^`]*)`")
JOB_IN_TABLE = re.compile(r"`([A-Z][A-Za-z0-9]*\.[a-z_][a-z0-9_]*)`")


def rules() -> dict[str, dict[str, Any]]:
    document = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    found: dict[str, dict[str, Any]] = {}
    for group in document["groups"]:
        for rule in group["rules"]:
            assert rule["alert"] not in found, f"{rule['alert']} is defined twice"
            found[rule["alert"]] = rule
    return found


def metrics_read(expression: str) -> set[str]:
    """The metrics an expression reads: a histogram's by the name of its ``_bucket``, ``_count`` or ``_sum``."""
    of_sample = {sample: definition.name for definition in METRICS for sample in definition.samples}
    return {of_sample.get(str(name), str(name)) for name in METRIC_NAME.findall(expression)}


def section(runbook: Path, heading: str) -> str:
    match = re.search(rf"^## {heading}\n(.*?)^## ", runbook.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert match is not None, f"{runbook.name} has no {heading} section"
    return match.group(1)


def detection(runbook: Path) -> str:
    return section(runbook, "Detection")


def test_each_catalog_detection_with_a_metric_has_exactly_its_alert() -> None:
    assert sorted(rules()) == sorted(CATALOG)


@pytest.mark.parametrize("alert", sorted(CATALOG))
def test_an_alert_reads_its_metric_holds_as_the_catalog_says_and_has_a_severity(alert: str) -> None:
    metric, holds, _ = CATALOG[alert]
    rule = rules()[alert]
    assert metric in metrics_read(rule["expr"])
    assert rule.get("for") == holds
    assert rule["labels"]["severity"] in {"warning", "critical"}
    assert rule["annotations"]["summary"].strip()


def test_every_expression_uses_only_metrics_the_server_registers() -> None:
    registered = {sample for definition in METRICS for sample in definition.samples}
    used = {name for rule in rules().values() for name in METRIC_NAME.findall(rule["expr"])}
    assert used - registered == set()


@pytest.mark.parametrize("alert", sorted(CATALOG))
def test_an_alert_links_to_a_runbook_whose_detection_names_the_alert_and_its_metric(alert: str) -> None:
    metric, _, runbook = CATALOG[alert]
    link = rules()[alert]["annotations"]["runbook_url"]
    assert link == f"docs/operations/runbooks/{runbook}"
    text = detection(ROOT / link)
    assert f"`{alert}`" in text
    assert f"`{metric}`" in text


def test_the_per_replica_job_rule_selects_exactly_the_jobs_that_run_on_every_replica() -> None:
    """A job without a lock runs on every replica, so its success on one replica says nothing of another; a job with
    a lock runs on whichever replica takes it, and selecting it would fire for every replica that lost the lock."""
    selectors = JOB_SELECTOR.findall(rules()["BatonScheduledJobStaleOnReplica"]["expr"])
    assert len(selectors) == 1
    selected = {name.replace("\\.", ".") for name in selectors[0].split("|")}

    assert selected == {job.name for job in scanned_jobs() if job.lock is None}


def test_the_scheduled_job_runbook_says_what_falls_behind_for_every_job() -> None:
    impact = section(ROOT / "docs/operations/runbooks/scheduled-job-stopped.md", "Impact")

    assert {job.name for job in scanned_jobs()} - set(JOB_IN_TABLE.findall(impact)) == set()
