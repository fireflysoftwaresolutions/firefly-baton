"""The Prometheus rules in ``deploy/observability/prometheus/`` under promtool: every expression parses and every rule
is well formed (``promtool check rules``), and the unit tests in ``baton-alerts.test.yaml`` pass (``promtool test
rules``), among them a scheduled job whose last success is older than twice its interval firing
``BatonScheduledJobStale``.

promtool runs from ``BATON_PROMTOOL`` or the ``PATH``; otherwise from the pinned Prometheus image in Docker, which
receives the two files on standard input, so no folder of the host has to be shared with the Docker host. With
neither, the tests are skipped with the reason.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tarfile
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "deploy/observability/prometheus"
FILES = ("baton-alerts.yaml", "baton-alerts.test.yaml")
PINNED = RULES / "Dockerfile"
"""Names the Prometheus image by digest, where Dependabot's docker updates find it."""
PROMETHEUS_IMAGE = PINNED.read_text(encoding="utf-8").split("\nFROM ", 1)[1].split()[0]
SECONDS = 300
EXTRACT = 'mkdir -p /tmp/rules && tar -xf - -C /tmp/rules && cd /tmp/rules && exec promtool "$@"'
"""The container's command: the two files from standard input, then promtool with the test's arguments."""
DOCKER_RUN = ("run", "--rm", "-i", "--network", "none", "--entrypoint", "/bin/sh", PROMETHEUS_IMAGE, "-c", EXTRACT)

Promtool = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _local(binary: str) -> Promtool:
    def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [binary, *arguments], cwd=RULES, capture_output=True, text=True, timeout=SECONDS, check=False
        )

    return run


def _archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name in FILES:
            archive.add(RULES / name, arcname=name)
    return buffer.getvalue()


def _in_docker(docker: str) -> Promtool:
    def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            [docker, *DOCKER_RUN, "promtool", *arguments],
            input=_archive(),
            capture_output=True,
            timeout=SECONDS,
            check=False,
        )
        return subprocess.CompletedProcess(
            completed.args, completed.returncode, completed.stdout.decode(), completed.stderr.decode()
        )

    return run


@pytest.fixture(scope="module")
def promtool() -> Promtool:
    binary = os.environ.get("BATON_PROMTOOL") or shutil.which("promtool")
    if binary:
        return _local(binary)
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("promtool is not on the PATH, BATON_PROMTOOL is not set, and Docker is not installed")
    probe = subprocess.run([docker, "info"], capture_output=True, timeout=30, check=False)
    if probe.returncode != 0:
        pytest.skip("promtool is not on the PATH, BATON_PROMTOOL is not set, and Docker does not answer")
    return _in_docker(docker)


def test_every_rule_is_well_formed_and_every_expression_parses(promtool: Promtool) -> None:
    result = promtool(["check", "rules", "baton-alerts.yaml"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SUCCESS" in result.stdout + result.stderr


def test_the_rule_tests_pass_among_them_a_stale_scheduled_job_firing(promtool: Promtool) -> None:
    result = promtool(["test", "rules", "baton-alerts.test.yaml"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "BatonScheduledJobStale" in (RULES / "baton-alerts.test.yaml").read_text(encoding="utf-8")


def test_the_promtool_image_is_pinned_by_digest_where_dependabot_updates_it() -> None:
    dependabot = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    tracked = {update["directory"] for update in dependabot["updates"] if update["package-ecosystem"] == "docker"}
    assert "/" + str(RULES.relative_to(ROOT)) in tracked
    assert re.fullmatch(r"quay\.io/prometheus/prometheus:v[0-9.]+@sha256:[0-9a-f]{64}", PROMETHEUS_IMAGE)
