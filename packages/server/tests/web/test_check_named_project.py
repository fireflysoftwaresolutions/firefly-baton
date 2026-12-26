"""A check that names its project answers a project the caller may not see as it answers one that does not exist
(R1.5, AC-137 (in part: on the web store)): 404 not-found, so the answer never tells an existing hidden project
from a missing one."""

import uuid

from baton_protocol.ids import encode
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_coordination_claims import Web, web  # noqa: F401 - the claims routes over HTTP

MISSING = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000dead")


def check_in(project: uuid.UUID) -> dict[str, object]:
    return {"project": encode("prj", project), "branch": "main", "paths": ["src/a.py"]}


def test_a_check_naming_a_hidden_project_answers_as_one_naming_a_missing_project(web: Web) -> None:  # noqa: F811
    """AC-137 (in part: the hidden project is the test store's) (R2.9): Ben, outside the team that owns the
    project, asks who holds src/a.py in it: 404."""
    web.world.store.single_sources[PROJECT] = SOURCE
    web.world.store.hidden_projects.add(PROJECT)
    web.world.store.hidden_projects.add(MISSING)  # the directory gives no role on a project that does not exist

    hidden = answer(web.client.post("/v1/checks", json=check_in(PROJECT), headers=bearer("ben")), "checkPaths", 404)
    missing = answer(web.client.post("/v1/checks", json=check_in(MISSING), headers=bearer("ben")), "checkPaths", 404)

    assert (hidden["slug"], hidden["detail"]) == (missing["slug"], missing["detail"]) == ("not-found", hidden["detail"])
