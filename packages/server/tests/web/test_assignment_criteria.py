"""Who answers for a step, over HTTP (R54.2): the accountable is one person, never a team or an agent. Every
answer, problems included, is checked against contracts/openapi.yaml."""

from __future__ import annotations

import uuid

from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.execution.application.runs import ANSWER_FOR_IT
from packages.server.tests.unit.execution.slices import Slice, member
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_execution_web import client, run_of, session_of, world

__all__ = ["client", "world"]  # the execution web fixtures

REASON = "Ben reviews every report of this study"


def test_a_team_or_an_agent_as_the_accountable_is_refused_and_a_person_is_made_accountable_and_told(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-292: Ana sets the accountable of "write the report" to a team, then to an agent: each is refused with 422
    "The accountable is one person." at /accountable and changes nothing. Then to Ben: Ben is accountable, and Ben
    alone is told that he answers for the step."""
    run = run_of(client, session_of(client), {"name": "write the report"})
    (step,) = run["steps"]
    path = f"/v1/runs/{run['id']}/steps/{step['id']}:assign"
    for prefix in ("team", "agt"):
        refused = client.post(
            path, json={"accountable": encode(prefix, uuid.uuid4()), "reason": REASON}, headers=bearer("ana-console")
        )
        problem = answer(refused, "assignStep", 422)
        assert problem["detail"] == "The accountable is one person."
        assert [error["pointer"] for error in problem["errors"]] == ["/accountable"]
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
    assert world.inbox.told == [(member("ben"), "assignment", step["id"], ANSWER_FOR_IT)]
