"""Problem type slugs agree with contracts/openapi.yaml."""

import re
from pathlib import Path

from baton_protocol.problems import PROBLEM_BASE, ProblemType, problem_type_uri

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"


def contract_slugs() -> set[str]:
    text = CONTRACT.read_text(encoding="utf-8")
    block = re.search(r"\n    ProblemType:\n      type: string\n      enum: \[(.*?)\]", text, re.DOTALL)
    assert block is not None, "ProblemType enum not found in the contract"
    return {slug.strip() for slug in block.group(1).replace("\n", " ").split(",")}


def test_every_contract_slug_is_a_problem_type_and_nothing_else() -> None:
    assert {member.value for member in ProblemType} == contract_slugs()


def test_the_type_uri_is_the_slug_under_the_base() -> None:
    assert PROBLEM_BASE == "https://baton.firefly.dev/problems/"
    assert problem_type_uri(ProblemType.CLAIM_CONFLICT) == "https://baton.firefly.dev/problems/claim-conflict"
    assert problem_type_uri("stale-version") == "https://baton.firefly.dev/problems/stale-version"
