"""A result's verification state follows its newest check, and getResult keeps every check as its history (R33.3,
R33.4, R33.7), over HTTP as the console and the CLI read it; every answer validates against contracts/openapi.yaml."""

# ruff: noqa: F811  (the test takes the imported ``web`` fixture as its argument)

from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_ledger import Web, record, web  # noqa: F401  (the ledger web fixture)

DIGEST = "d" * 64


def test_a_passing_pytest_after_a_failed_one_makes_the_commit_passed_and_its_history_shows_both_checks(
    web: Web,
) -> None:
    """AC-121: commit ``a1b2c3d`` has a failed check ``pytest`` at 10:00; a passing ``pytest`` check with output
    digest D is attached at 10:30. The result is passed, and its history shows both checks, each with the command
    ``pytest``, its outcome, its output digest and who ran it."""
    created = answer(record(web), "recordResult", 201)
    checks = f"/v1/results/{created['id']}/checks"
    failed = {"command": "pytest", "outcome": "failed", "output_sha256": "f" * 64}
    answer(web.client.post(checks, headers=bearer("ben"), json=failed), "recordCheck", 201)
    web.harness.clock.advance(minutes=30)
    passed = {"command": "pytest", "outcome": "passed", "output_sha256": DIGEST}
    answer(web.client.post(checks, headers=bearer("cara"), json=passed), "recordCheck", 201)

    read = answer(web.client.get(f"/v1/results/{created['id']}", headers=bearer("ana")), "getResult", 200)

    assert read["state"] == "passed"
    history = [
        (c["command"], c["outcome"], c["output_sha256"], c["ran_by"]["member"]["display_name"], c["ran_at"])
        for c in read["checks"]
    ]
    assert history == [
        ("pytest", "passed", DIGEST, "Cara", "2026-12-21T10:30:00.000000Z"),
        ("pytest", "failed", "f" * 64, "Ben", "2026-12-21T10:00:00.000000Z"),
    ]
