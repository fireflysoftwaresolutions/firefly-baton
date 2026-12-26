"""AB-14: a revoked session token fails on every replica within 5 seconds, and its session's claims are released."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from e2e.harness import processes
from e2e.harness.api import Api
from e2e.harness.server import BatonServer, ServerSettings
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, get_claim

BOUND_SECONDS = 5.0


@pytest.fixture
def second_replica(baton_settings: ServerSettings, artifacts: Path) -> Iterator[BatonServer]:
    """Another server process on the same database: a replica of the same deployment."""
    settings = replace(baton_settings, port=processes.free_port())
    with BatonServer(settings, log=artifacts / "replica.log") as replica:
        yield replica


@pytest.mark.criteria("AB-14")
def test_a_revoked_session_token_fails_on_every_replica(acme: Acme, ana: Seat, second_replica: BatonServer) -> None:
    started = ana.api.call(
        "startSession", body={"host_kind": "codex", "host_session_id": "ana-codex-replicas", "hooks": "active"}
    ).expect(201)
    session = started.json()["session"]["id"]
    secret = started.json()["session_token"]
    held = claim(ana.api, acme.project(), ["src/a.py"], session=session)["claim"]
    replicas = [Api(acme.server_url, token=secret["token"]), Api(second_replica.url, token=secret["token"])]
    assert [replica.call("getMe").status for replica in replicas] == [200, 200]  # both know the token first

    # Only the person revokes a token: Ana does it in her console, and a refusal fails here, not as a timeout.
    ana.device.owner.api.call(
        "revokeToken", path={"tokenId": secret["token_info"]["id"]}, body={"reason": "copied by mistake"}
    ).expect(200)
    deadline = time.monotonic() + BOUND_SECONDS
    for replica in replicas:
        eventually(
            lambda replica=replica: True if replica.call("getMe").status == 401 else None,
            timeout=max(0.0, deadline - time.monotonic()),
            what=f"401 from {replica.base_url}",
        )
    eventually(
        lambda: True if get_claim(ana.api, held["id"])["state"] == "released" else None,
        timeout=max(0.0, deadline - time.monotonic()),
        what="the session's claim to be released",
    )
