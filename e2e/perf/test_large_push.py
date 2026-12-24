"""A very large push is checked in batches within budget (AC-60, R5.6, NFR-1, EC-16; D922): the real ``pre-push`` hook
of the ``baton`` CLI checks a push whose commit changes 100,000 paths of the data set's monorepo, none under a foreign
claim, against the server under the NFR-6 load, over loopback.

The hook sends 10 batches of at most 10,000 paths, every path is checked (it prints no "paths were not checked"
line), and ``pre-push`` finishes within 15 seconds. Each batch's server time, read from the server's access log, is
judged against NFR-1's budget for a check of 10,000 paths (3 seconds). The hook itself gives a batch 1.5 seconds
(``BATCH_BUDGET``): it takes a batch the server answers later than that for an outage, skips baton for 30 seconds and
says it works uncoordinated, which leaves the rest of the push unchecked. Unanswered batches, unchecked paths and a
load that did not hold block the release beside the budgets.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from e2e.harness import processes
from e2e.harness.cli import ClientMachine
from e2e.harness.gitrepo import GitRepository
from e2e.perf.budgets import PUSH, PUSH_BATCH
from e2e.perf.world import FREE, Load, World, access_log, load_problems, requests_to

pytestmark = pytest.mark.perf

PATHS = 100_000
BATCHES = 10
HOOK_BATCH_BUDGET_MS = 1_500
"""What the git hook waits for each batch (baton_cli.hook.git_hook.BATCH_BUDGET)."""
NOT_CHECKED = "paths were not checked"
UNCOORDINATED = "working uncoordinated"
"""What the hook prints when a batch it waited for did not answer: it skips baton for 30 seconds (the outage window)."""


def fast_import(base: str, branch: str, folder: str) -> bytes:
    """A ``git fast-import`` stream: one commit on ``branch``, after ``base``, that adds ``PATHS`` files."""
    content = b"a section of the handbook\n"
    message = f"docs: add {PATHS:,} pages".encode()
    lines = [
        b"blob",
        b"mark :1",
        b"data %d" % len(content),
        content,
        f"commit refs/heads/{branch}".encode(),
        b"committer Ana <ana@example.org> 1766600000 +0000",
        b"data %d" % len(message),
        message,
        f"from {base}".encode(),
        *(f"M 100644 :1 {folder}/{index // 1000:03}/{index:06}.md".encode() for index in range(PATHS)),
        b"",
    ]
    return b"\n".join(lines)


@pytest.mark.criteria("AC-60")
def test_a_push_of_100000_paths_is_checked_in_10_batches_within_15_seconds(
    world: World, load: Load, hold: Callable[..., Any], tmp_path: Path
) -> None:
    machine = ClientMachine(tmp_path / "machine", world.url, device_token=world.token, extra={"BATON_DEBUG": "1"})
    repository = GitRepository.create(tmp_path / "handbook", machine, remote=world.remote)
    base = repository.head()
    branch = f"handbook-{uuid.uuid4().hex[:8]}"
    imported = processes.run(
        ["git", "fast-import", "--quiet"],
        cwd=repository.root,
        env=machine.environment(),
        timeout=300,
        stdin=fast_import(base, branch, f"{FREE}/{branch}"),
    )
    assert imported.returncode == 0, imported.stderr_text
    head = repository.git("rev-parse", f"refs/heads/{branch}").stdout_text.strip()
    before = len(access_log(world.log))

    started = time.monotonic()
    pushed = machine.baton(
        "git-hook",
        "pre-push",
        "origin",
        world.remote,
        cwd=repository.root,
        stdin=f"refs/heads/{branch} {head} refs/heads/{branch} {base}\n".encode(),
        timeout=60,
    )
    ended = time.monotonic()

    batches = requests_to(world.log, "/v1/git-events", after=before, count=BATCHES)
    server_ms = [request.server_ms for request in batches if request.status == 200]
    problems = load_problems(load, started, ended)
    if pushed.returncode != 0:
        problems.append(f"pre-push exited {pushed.returncode}: {pushed.stderr_text.strip()[-300:]}")
    if len(server_ms) != BATCHES:
        answered = [request.status for request in batches]
        problems.append(f"pre-push of {PATHS:,} paths: {len(server_ms)} of {BATCHES} batches answered 200 {answered}")
    if NOT_CHECKED in pushed.stderr_text or UNCOORDINATED in pushed.stderr_text:
        problems.append(f"pre-push of {PATHS:,} paths left paths unchecked: {pushed.stderr_text.strip()[-300:]}")
    seen = {
        "paths": PATHS,
        "batches": len(batches),
        "load_rate": round(load.rate_between(started, ended), 1),
        "over_hook_batch_budget": sum(1 for each in server_ms if each >= HOOK_BATCH_BUDGET_MS),
    }
    hold([(PUSH_BATCH, server_ms), (PUSH, [(ended - started) * 1000])], problems=problems, **seen)
