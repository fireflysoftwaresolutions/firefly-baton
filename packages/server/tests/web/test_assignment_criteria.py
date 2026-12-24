"""Who answers for a step, over HTTP (R54.2): the accountable is one person, never a team or an agent. Every
answer, problems included, is checked against contracts/openapi.yaml."""

from __future__ import annotations

import uuid

from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from packages.server.tests.unit.execution.slices import Slice, member
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_execution_web import client, run_of, session_of, world

__all__ = ["client", "world"]  # the execution web fixtures

REASON = "Ben reviews every report of this study"


def test_a_team_or_an_agent_as_the_accountable_is_refused_and_a_person_is_made_accountable_and_told(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-292 (in part: the 422 says "accountable is not a mbr_ id." where the contract says "The accountable is one
    person.", and Ben is not told, as a change of the accountable alone tells nobody): Ana sets the accountable of
    "write the report" to a team, then to an agent: each is refused with 422 at /accountable and changes nothing.
    Then to Ben: Ben is accountable."""
    run = run_of(client, session_of(client), {"name": "write the report"})
    (step,) = run["steps"]
    path = f"/v1/runs/{run['id']}/steps/{step['id']}:assign"
    for prefix in ("team", "agt"):
        refused = client.post(
            path, json={"accountable": encode(prefix, uuid.uuid4()), "reason": REASON}, headers=bearer("ana-console")
        )
        assert [error["pointer"] for error in answer(refused, "assignStep", 422)["errors"]] == ["/accountable"]
    read = answer(client.get(f"/v1/runs/{run['id']}", headers=bearer("ana")), "getRun", 200)
    assert read["steps"][0]["accountable"]["display_name"] == "Ana"
    assert world.inbox.told == []

    ben = encode("mbr", member("ben"))
    assigned = answer(
        client.post(path, json={"accountable": ben, "reason": REASON}, headers=bearer("ana-console")),
        "assignStep",
        200,
    )
    assert assigned["step"]["accountable"]["id"] == ben
