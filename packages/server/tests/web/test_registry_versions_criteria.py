"""Withdrawing a registry version over HTTP (R16.14, R48.4): a version is withdrawn only in favor of a later one that
fixes it, with a reason. Every answer, problems included, is checked against contracts/openapi.yaml."""

from __future__ import annotations

from typing import Any

from packages.server.tests.unit.registry.test_registry_services import REASON, memo
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_registry import Web, catalog, publish, web

__all__ = ["catalog", "web"]  # the web registry's fixtures


def withdraw(web: Web, version: int, fixed_by: str, reason: str, key: str) -> Any:
    return web.client.post(
        f"/v1/schemas/result-kind/memo/versions/{version}:withdraw",
        headers=bearer("ada", **{"Idempotency-Key": key}),
        json={"fixed_by": fixed_by, "reason": reason},
    )


def versions(web: Web) -> list[tuple[int, str | None]]:
    page = answer(
        web.client.get("/v1/schemas/result-kind/memo/versions", headers=bearer("may")), "listSchemaVersions", 200
    )
    return [(item["version"], item["withdrawn_by"]) for item in page["items"]]


def test_a_version_is_withdrawn_only_by_a_newer_one_that_fixes_it_and_with_a_reason_of_ten_characters(
    web: Web,
) -> None:
    """AC-274 (in part: the console's Work types page offers no Withdraw dialog, it is read only): versions 1, 2 and
    3 of a kind are published. A withdrawal of version 3, the latest, is refused with 422 whichever version it names
    as its fix, and so is one of version 2 with a reason of 9 characters; nothing is withdrawn. Version 2 is then
    withdrawn in favor of version 3 with a reason."""
    refs = []
    for number in (1, 2, 3):
        based_on = {"based_on": refs[-1]} if refs else {}
        published = publish(
            web, "ada", "result-kind", "memo", document=memo(), reason=REASON, key=f"v{number}", **based_on
        )
        refs.append(answer(published, "publishSchemaVersion", 201)["ref"])
    first, second, third = refs

    for fix, key in ((second, "w3-by-2"), (first, "w3-by-1"), (third, "w3-by-3")):
        refused = answer(withdraw(web, 3, fix, REASON, key), "withdrawSchemaVersion", 422)
        assert refused["errors"][0]["pointer"] == "/fixed_by", refused
    short = answer(withdraw(web, 2, third, "Too vague", "w2-short"), "withdrawSchemaVersion", 422)
    assert short["errors"][0]["pointer"] == "/reason", short
    assert versions(web) == [(3, None), (2, None), (1, None)]

    withdrawn = answer(withdraw(web, 2, third, REASON, "w2"), "withdrawSchemaVersion", 200)
    assert (withdrawn["withdrawn_by"], withdrawn["withdraw_reason"]["text"]) == (third, REASON)
    assert versions(web) == [(3, None), (2, third), (1, None)]
