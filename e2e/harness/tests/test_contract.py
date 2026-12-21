"""The contract map builds URLs from contracts/openapi.yaml and refuses answers the contract does not allow."""

from __future__ import annotations

import pytest

from e2e.harness.contract import Contract, ContractViolationError

META = {
    "service": "firefly-baton",
    "version": "26.12.0",
    "api_versions": ["v1"],
    "time": "2026-12-21T10:00:00.000000Z",
    "auth": {"device_authorization_endpoint": "/v1/auth/device/code"},
    "limits": {"patterns_per_claim": 100, "paths_per_check": 10000},
}


@pytest.fixture(scope="module")
def contract() -> Contract:
    return Contract.load()


def test_builds_the_path_of_an_operation_with_encoded_parameters(contract: Contract) -> None:
    renew = contract.operation("renewClaim")
    assert (renew.method, renew.url({"claimId": "clm_01jf/x y"})) == ("post", "/v1/claims/clm_01jf%2Fx%20y:renew")


def test_refuses_an_operation_called_without_its_path_parameter(contract: Contract) -> None:
    with pytest.raises(KeyError, match="claimId"):
        contract.operation("renewClaim").url({})


def test_knows_which_operations_take_an_idempotency_key(contract: Contract) -> None:
    create = contract.operation("createClaim").header_parameters(contract)
    check = contract.operation("checkPaths").header_parameters(contract)
    assert ("idempotency-key" in create, "idempotency-key" in check) == (True, False)


def test_accepts_an_answer_that_matches_its_schema(contract: Contract) -> None:
    contract.validate_answer(contract.operation("getMeta"), 200, "application/json", META)


def test_refuses_an_answer_missing_a_required_member(contract: Contract) -> None:
    incomplete = {key: value for key, value in META.items() if key != "limits"}
    with pytest.raises(ContractViolationError, match="'limits' is a required property"):
        contract.validate_answer(contract.operation("getMeta"), 200, "application/json", incomplete)


def test_refuses_a_status_the_operation_does_not_declare(contract: Contract) -> None:
    with pytest.raises(ContractViolationError, match="answered 201"):
        contract.validate_answer(contract.operation("getMeta"), 201, "application/json", META)


def test_checks_error_answers_against_the_problem_schema(contract: Contract) -> None:
    with pytest.raises(ContractViolationError, match="'title' is a required property"):
        contract.validate_answer(
            contract.operation("createClaim"), 409, "application/problem+json", {"type": "x", "status": 409}
        )


def test_validates_a_named_schema(contract: Contract) -> None:
    with pytest.raises(ContractViolationError, match="HookAnswer"):
        contract.validate("HookAnswer", {"decision": "maybe"})
