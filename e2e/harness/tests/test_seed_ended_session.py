"""A second seed run after a session of the demo world ended the server's way, on a server of its own.

Ana's Claude Code hands the drafts folder to Lea: the handoff carries Ana's claim on ``drafts/**``. When that
session ends (its host's end hook, or the stale timeout overnight), the server keeps the claim, which the pending
handoff carries until Lea accepts it or the handoff expires (claims.md P10 and P13). A later run of the seed starts a
new session for Ana and must find that claim and the handoff as they are, not claim the drafts again.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.keycloak import Keycloak
from e2e.harness.postgres import NATIVE_URL_VARIABLE, postgres_17
from e2e.harness.seed import DemoWorld, Target, demo_server, seed_demo_world


@pytest.fixture(scope="module")
def target(keycloak_server: Keycloak, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Target]:
    if os.environ.get(NATIVE_URL_VARIABLE):
        pytest.skip("the demo server needs a PostgreSQL cluster of its own; the native one holds the suite's roles")
    logs = tmp_path_factory.mktemp("demo-world-ended-session")
    with postgres_17() as postgres, demo_server(postgres, keycloak_server, logs) as served:
        yield served


def drafts_claim(world: DemoWorld, claim_id: str) -> dict[str, Any]:
    return world.api("ana").call("getClaim", path={"claimId": claim_id}).expect(200).json()


def test_a_run_after_the_drafts_session_ended_finds_the_claim_its_handoff_carries(target: Target) -> None:
    first = seed_demo_world(target)
    session = first.sessions["ses-ana-drafts"]
    claim = first.claims["drafts"]
    ended = Api(first.server_url, token=first.session_tokens["ses-ana-drafts"]).call(
        "endSession", path={"sessionId": session}, body={"reason": "host_end"}
    )
    assert ended.status == 202
    carried = drafts_claim(first, claim)

    again = seed_demo_world(target)

    assert again.report.refused == []
    assert again.claims["drafts"] == claim
    assert again.sessions["ses-ana-drafts"] != session  # a new session of Ana's, the ended one stays ended
    after = drafts_claim(again, claim)
    assert (after["state"], after["carried_by"]) == ("granted", carried["carried_by"])
