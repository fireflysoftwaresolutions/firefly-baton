"""A changed approved plan goes back to draft (R26.2, R26.3, R26.4), over HTTP as the console reads it: the revision
that resets an approval answers the version that approval covered as ``approval_reset_from``, which the console's
changelog line names ("the approval of version 2 no longer holds")."""

from __future__ import annotations

import hashlib

from baton_protocol.ids import encode
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import BODY, Web, web  # noqa: F401 - the work items' served fixture


def test_revising_a_plan_approved_at_version_2_makes_draft_version_4_whose_revision_names_version_2(
    web: Web,  # noqa: F811 - the fixture imported above
) -> None:
    """AC-101: a maintainer approves version 2 of P-1, so P-1 is approved at version 3, the same body written as the
    next version; Ana revises its body with a reason. P-1 is draft at version 4, which stores the full body and its
    SHA-256, and version 4's revision names version 2 as the approval it reset, the version the console's changelog
    line names."""
    sent = {"kind": "spec", "title": "Invoice export", "body": BODY, "project": encode("prj", web.harness.project)}
    created = answer(web.client.post("/v1/plans", headers=bearer("ben"), json=sent), "createPlan", 201)
    path = f"/v1/plans/{created['id']}"
    second = BODY + "- **R2** One file per currency.\n"
    answer(
        web.client.post(
            f"{path}/revisions",
            headers=bearer("ben", **{"If-Match": '"1"'}),
            json={"body": second, "reason": "currencies"},
        ),
        "revisePlan",
        201,
    )
    approved = answer(
        web.client.post(f"{path}:approve", headers=bearer("ana"), json={"version": 2}), "approvePlan", 200
    )
    assert (approved["state"], approved["version"], approved["body"]["text"]) == ("approved", 3, second)
    changed = second + "- **R3** XLSX as well.\n"

    revised = web.client.post(
        f"{path}/revisions",
        headers=bearer("ana", **{"If-Match": '"3"'}),
        json={"body": changed, "reason": "XLSX was asked for"},
    )

    draft = answer(revised, "revisePlan", 201)
    assert (draft["state"], draft["version"]) == ("draft", 4)
    stored = answer(web.client.get(f"{path}?version=4", headers=bearer("carl")), "getPlan", 200)
    assert (stored["body"]["text"], stored["sha256"]) == (changed, hashlib.sha256(changed.encode()).hexdigest())
    revisions = answer(web.client.get(f"{path}/revisions", headers=bearer("carl")), "listPlanRevisions", 200)
    newest = revisions["items"][0]
    assert (newest["version"], newest["sha256"], newest["approval_reset_from"]) == (4, stored["sha256"], 2)
    assert [r["approval_reset_from"] for r in revisions["items"][1:]] == [None, None, None]
