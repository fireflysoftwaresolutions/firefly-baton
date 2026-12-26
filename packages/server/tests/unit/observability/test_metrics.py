"""The server's metrics (ADR 0037, NFR-14): every definition is served once registered, labels carry ids and fixed
names only, and the expiry lag keeps growing while the sweeper does not pass.

prometheus_client's collectors are process-global, so each test reads a value before and after its change."""

from __future__ import annotations

import math
import uuid

import pytest
from prometheus_client import REGISTRY, generate_latest
from pyfly.observability.metrics import MetricsRegistry

from baton_protocol.ids import encode
from baton_server.shared.observability.metrics import (
    BREAKER_OPEN,
    CHECKPOINT_STALE_CHAINS,
    EXPIRY_LAG,
    JOB_INTERVAL,
    JOB_LAST_FAILURE,
    JOB_LAST_SUCCESS,
    METRICS,
    SIGN_IN_STARTS_RATE_LIMITED,
    VERIFICATION_FAILURES,
    BatonMetrics,
    ExpiryLag,
)

PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def metrics() -> BatonMetrics:
    return BatonMetrics(MetricsRegistry())


def test_every_metric_is_served_once_the_bean_registers_them(metrics: BatonMetrics) -> None:
    served = generate_latest(REGISTRY).decode()
    missing = [definition.name for definition in METRICS if f"# HELP {definition.name} " not in served]
    assert missing == []
    assert all(definition.name.startswith("baton_") for definition in METRICS)
    assert len({definition.name for definition in METRICS}) == len(METRICS)


def test_the_breaker_gauge_is_one_while_open_and_zero_once_closed(metrics: BatonMetrics) -> None:
    metrics.breaker_open("identity-provider", True)
    assert metrics.sample(BREAKER_OPEN.name, dependency="identity-provider") == 1.0
    metrics.breaker_open("identity-provider", False)
    assert metrics.sample(BREAKER_OPEN.name, dependency="identity-provider") == 0.0


@pytest.mark.parametrize(
    "dependency", ["https://id.example.org/realms/baton", "Identity-Provider", "", "a" * 42, "identity provider"]
)
def test_a_breaker_label_is_a_fixed_dependency_name_never_a_url_or_free_text(
    metrics: BatonMetrics, dependency: str
) -> None:
    with pytest.raises(ValueError, match="dependency"):
        metrics.breaker_open(dependency, True)
    assert metrics.sample(BREAKER_OPEN.name, dependency=dependency) is None


@pytest.mark.parametrize("route", ["/auth/login?return_to=/x", "/auth/callback", "203.0.113.9", "acme", ""])
def test_a_sign_in_refusal_label_is_one_of_the_two_sign_in_starts_never_an_address_or_a_path_typed(
    metrics: BatonMetrics, route: str
) -> None:
    with pytest.raises(ValueError, match="sign-in route"):
        metrics.sign_in_start_rate_limited(route)
    assert metrics.sample(SIGN_IN_STARTS_RATE_LIMITED.name, route=route) is None


def test_a_verification_failure_counts_under_the_project_typeid_or_empty_for_other_chains(
    metrics: BatonMetrics,
) -> None:
    project = encode("prj", PROJECT)
    before_project = metrics.sample(VERIFICATION_FAILURES.name, project=project) or 0.0
    before_other = metrics.sample(VERIFICATION_FAILURES.name, project="") or 0.0
    metrics.verification_failed(PROJECT)
    metrics.verification_failed(PROJECT)
    metrics.verification_failed(None)
    assert metrics.sample(VERIFICATION_FAILURES.name, project=project) == before_project + 2
    assert metrics.sample(VERIFICATION_FAILURES.name, project="") == before_other + 1
    assert metrics.sample(VERIFICATION_FAILURES.name, project=str(PROJECT)) is None


def test_only_an_unlabelled_gauge_can_be_computed_at_scrape_time(metrics: BatonMetrics) -> None:
    with pytest.raises(ValueError, match="not an unlabelled baton gauge"):
        metrics.bind(BREAKER_OPEN, lambda: 1.0)
    with pytest.raises(ValueError, match="not an unlabelled baton gauge"):
        metrics.bind(VERIFICATION_FAILURES, lambda: 1.0)
    with pytest.raises(ValueError, match="at least 0"):
        metrics.checkpoint_stale_chains(-1)
    metrics.checkpoint_stale_chains(3)
    assert metrics.sample(CHECKPOINT_STALE_CHAINS.name) == 3.0


def test_the_expiry_lag_is_unknown_until_the_sweeper_first_passes(metrics: BatonMetrics) -> None:
    ExpiryLag(metrics, clock=Clock())
    value = metrics.sample(EXPIRY_LAG.name)
    assert value is not None
    assert math.isnan(value)


def test_the_expiry_lag_grows_by_a_second_each_second_the_sweeper_does_not_pass(metrics: BatonMetrics) -> None:
    clock = Clock()
    lag = ExpiryLag(metrics, clock=clock)
    lag.observe(0.0)
    clock.now += 0.5
    assert metrics.sample(EXPIRY_LAG.name) == 0.0  # a claim due right after the pass waits for the next one
    clock.now += 6.5
    assert metrics.sample(EXPIRY_LAG.name) == 6.0  # 7 s without a pass: a claim due after it waited 6 s
    lag.observe(2.0)
    clock.now += 1.0
    assert metrics.sample(EXPIRY_LAG.name) == 3.0  # the claim 2 s overdue at the pass has waited 1 s more


@pytest.mark.parametrize("seconds", [-0.1, math.nan, math.inf])
def test_an_expiry_lag_is_a_finite_count_of_seconds(metrics: BatonMetrics, seconds: float) -> None:
    lag = ExpiryLag(metrics, clock=Clock())
    with pytest.raises(ValueError, match="finite number of seconds"):
        lag.observe(seconds)


@pytest.mark.parametrize(
    "job", ["", "SignInHourly", "SignInHourly.run; DROP", "org_0193e2a4.retention", "Señal.run", f"A.{'b' * 81}"]
)
def test_a_job_label_is_a_class_and_method_name_never_free_text(metrics: BatonMetrics, job: str) -> None:
    with pytest.raises(ValueError, match=r"Class\.method"):
        metrics.job_succeeded(job, 1.0)
    with pytest.raises(ValueError, match=r"Class\.method"):
        metrics.job_failed(job, 1.0)
    assert metrics.sample(JOB_LAST_SUCCESS.name, scheduled_job=job) is None
    assert metrics.sample(JOB_LAST_FAILURE.name, scheduled_job=job) is None


@pytest.mark.parametrize("interval", [0.0, -60.0, math.nan, math.inf])
def test_a_job_is_taken_up_only_with_a_finite_interval_above_zero(metrics: BatonMetrics, interval: float) -> None:
    with pytest.raises(ValueError, match="interval"):
        metrics.job_scheduled("MetricsCheck.unschedulable", interval, 1.0)
    assert metrics.sample(JOB_INTERVAL.name, scheduled_job="MetricsCheck.unschedulable") is None


def test_one_path_checks_are_served_with_a_bucket_at_the_200_ms_budget_from_the_start(metrics: BatonMetrics) -> None:
    """NFR-14's alert reads one-path checks' p99 against NFR-1's 200 ms: the bound is a bucket, never interpolated,
    and a replica serves the series at 0 before its first check, so rate() counts that check."""
    served = generate_latest(REGISTRY).decode()
    assert 'baton_claim_check_duration_seconds_bucket{le="0.2",operation="check",paths="1"}' in served
    assert 'baton_claim_check_duration_seconds_bucket{le="0.05",operation="check",paths="1"}' in served
