"""One batch of a large push is answered within the time the git hook waits for it (R5.6, NFR-1, EC-16): the
``pre-push`` hook sends a push's paths in batches of 10,000 and gives each batch 1.5 seconds (``BATCH_BUDGET`` of
``baton_cli.hook.git_hook``); a batch the server answers later is taken for an outage, and the rest of the push goes
unchecked for 30 seconds.

This times the batch alone: ``/v1/git-events`` ``push.intent`` events built as the hook builds them, each naming
10,000 files a new commit creates in the data set's monorepo, sent one after the other to a server of its own on the
NFR-6 data set, with no other request on that server. Each batch's server time, read from the server's access log,
must be under the hook's 1.5 seconds. ``test_large_push`` measures the whole push under the NFR-6 load.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from e2e.harness.postgres import BatonDatabase
from e2e.harness.server import BatonServer, ServerSettings
from e2e.perf.world import FREE, MONOREPO, ORG, TEAM, device_tokens, server_times

pytestmark = pytest.mark.perf

PATHS = 10_000
BATCHES = 5
HOOK_BATCH_BUDGET_MS = 1_500
"""What the git hook waits for each batch (baton_cli.hook.git_hook.BATCH_BUDGET)."""
STARTUP_SECONDS = 180.0


@pytest.fixture(scope="module")
def quiet(nfr6_database: BatonDatabase, keeper: None, artifacts: Path) -> Iterator[tuple[str, str, str, Path]]:
    """A server of its own on the NFR-6 data set: its URL, a device token of a member of the monorepo's team, the
    monorepo's remote and the server's access log."""
    del keeper
    (monorepo,) = nfr6_database.fetch(MONOREPO, ORG)
    team = [(row["member_id"], row["device_id"]) for row in nfr6_database.fetch(TEAM, ORG, monorepo["source_id"])]
    (token,) = asyncio.run(device_tokens(nfr6_database, team[:1]))
    log = artifacts / "perf-push-batch-server.log"
    settings = ServerSettings(
        database_url=nfr6_database.app_url,
        extra={
            "PYFLY_WEB_REQUEST_LOGGING_ENABLED": "true",
            "PYFLY_LOGGING_FORMAT": "json",
            "PYFLY_LOGGING_LEVEL_ROOT": "INFO",
        },
    )
    server = BatonServer(settings, log=log)
    server.start(timeout=STARTUP_SECONDS)
    try:
        yield server.url, token, f"https://{monorepo['normalized_url']}.git", log
    finally:
        server.stop()


def push_batch(remote: str, branch: str, attempt: str) -> dict[str, object]:
    """The first batch of a push of ``PATHS`` new files on ``branch``, as ``baton_cli.hook.git_hook`` builds it."""
    return {
        "v": 1,
        "event": "push.intent",
        "repo": {"remote": remote, "branch": branch, "head": "c" * 40},
        "session_hint": {"session": None, "host_kind": None, "host_session_id": None},
        "paths": [
            {"path": f"{FREE}/{branch}/{index // 1000:03}/{index:06}.md", "op": "create"} for index in range(PATHS)
        ],
        "held_tokens": [],
        "commit": None,
        "batch": {"index": 0, "count": 10},
        "client": {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "idempotency_key": f"git:{attempt}:0"},
        "push": {"remote_ref": f"refs/heads/{branch}", "commits": ["c" * 40]},
    }


def test_a_push_batch_of_10000_paths_is_answered_within_the_hooks_wait(quiet: tuple[str, str, str, Path]) -> None:
    url, token, remote, log = quiet
    measured: list[str] = []
    with httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=60) as client:
        for run in range(1 + BATCHES):
            attempt = uuid.uuid4().hex
            transaction = f"perf-push-batch-{attempt}"
            answer = client.post(
                "/v1/git-events",
                json=push_batch(remote, f"handbook-{attempt[:8]}", attempt),
                headers={"X-Transaction-Id": transaction, "Idempotency-Key": f"git:{attempt}:0"},
            )
            assert answer.status_code == 200, answer.text[:300]
            assert answer.json()["coordinated"] is True, answer.text[:300]
            if run:
                measured.append(transaction)
    server_ms = server_times(log, measured)
    late = [round(each) for each in server_ms if each >= HOOK_BATCH_BUDGET_MS]
    assert not late, (
        f"{len(late)} of {BATCHES} batches of {PATHS:,} paths took the hook's {HOOK_BATCH_BUDGET_MS:,} ms or more: "
        f"server times {[round(each) for each in server_ms]} ms"
    )
