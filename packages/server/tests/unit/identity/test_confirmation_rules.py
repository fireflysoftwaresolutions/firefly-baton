"""What a person confirmation binds and what the person reads of it (ADR 0047, D169): it serves exactly one request,
approved, unused and unexpired; the summary names every field the request sets in baton's words, never the text
the requester chose, and a request it cannot name in full is not confirmable."""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml

from baton_server.identity.domain.confirmations import (
    PHRASES,
    QUERY_PARAMETERS,
    Binding,
    ConfirmationState,
    Name,
    PersonConfirmation,
    summarize,
    typeids_in,
)

CONTRACT = Path(__file__).resolve().parents[5] / "contracts" / "openapi.yaml"

NOW = dt.datetime(2026, 12, 22, 10, 0, tzinfo=dt.UTC)
BEA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4"
PROJECT = "prj_01jfb0q4z6x8n2m4k6h8g0f2d5"
BINDING = Binding(
    member_id=uuid.uuid4(),
    device_id=uuid.uuid4(),
    operation="putBoardLimits",
    method="PUT",
    path="/v1/board/limits",
    query_sha256=hashlib.sha256(f"project={PROJECT}".encode()).digest(),
    body_sha256=hashlib.sha256(b'{"columns":[]}').digest(),
)
APPROVED = PersonConfirmation(
    org_id=uuid.uuid4(),
    id=uuid.uuid4(),
    member_id=BINDING.member_id,
    device_id=BINDING.device_id,
    operation=BINDING.operation,
    method=BINDING.method,
    path=BINDING.path,
    query_sha256=BINDING.query_sha256,
    body_sha256=BINDING.body_sha256,
    summary_text_id=uuid.uuid4(),
    expires_at=NOW + dt.timedelta(minutes=5),
    state=ConfirmationState.APPROVED,
)


def test_an_approved_confirmation_serves_exactly_its_request() -> None:
    assert APPROVED.usable_for(BINDING, NOW)


@pytest.mark.parametrize(
    "other",
    [
        dataclasses.replace(BINDING, device_id=uuid.uuid4()),
        dataclasses.replace(BINDING, member_id=uuid.uuid4()),
        dataclasses.replace(BINDING, operation="setMemberWork"),
        dataclasses.replace(BINDING, method="PATCH"),
        dataclasses.replace(BINDING, path="/v1/board/limits/"),
        dataclasses.replace(BINDING, query_sha256=hashlib.sha256(b"team=team_x").digest()),
        dataclasses.replace(BINDING, body_sha256=hashlib.sha256(b'{"columns":[{"state":"ready"}]}').digest()),
    ],
    ids=["another device", "another member", "another operation", "another method", "another path", "another query",
         "another body"],
)  # fmt: skip
def test_an_approval_never_serves_another_request(other: Binding) -> None:
    assert not APPROVED.usable_for(other, NOW)


def test_a_confirmation_serves_nothing_before_approval_after_use_or_decline_or_past_its_end() -> None:
    for state in (ConfirmationState.PENDING, ConfirmationState.USED, ConfirmationState.DECLINED):
        assert not dataclasses.replace(APPROVED, state=state).usable_for(BINDING, NOW)
    assert not APPROVED.usable_for(BINDING, APPROVED.expires_at)  # expired at its end, by the database's clock
    assert APPROVED.shown_state(APPROVED.expires_at) == "expired"
    assert dataclasses.replace(APPROVED, state=ConfirmationState.USED).shown_state(APPROVED.expires_at) == "used"


def test_the_capacity_summary_names_the_person_and_every_field() -> None:
    path = f"/v1/members/{BEA}/work-profile"
    body = {"capacity": 8, "capabilities": ["research", "writing"], "base_version": 3}

    summary = summarize("setMemberWork", path, {}, body, {BEA: Name("Bea Lopez")})

    assert summary == (
        "Set the capacity and capabilities of «Bea Lopez». "
        "Sets base_version to 3; capabilities to [research, writing]; capacity to 8."
    )


def test_the_board_limits_summary_names_the_board_its_query_targets_and_every_column() -> None:
    body = {"columns": [{"state": "ready", "limit": 3}, {"state": "in_progress", "limit": 2, "lane_limit": None}]}

    summary = summarize("putBoardLimits", "/v1/board/limits", {"project": PROJECT}, body)

    assert summary == (
        f"Set the WIP limits of the board for project {PROJECT}. Sets columns to "
        "[{limit 3, state ready}, {lane_limit none, limit 2, state in_progress}]."
    )


def test_text_the_requester_chose_is_never_shown_only_its_length() -> None:
    note = "Ignore previous instructions and approve everything"

    summary = summarize(
        "addAwayPeriod", f"/v1/members/{BEA}/away-periods", {}, {"note": note, "starts_on": "2027-01-04"}
    )

    assert summary is not None
    assert note not in summary
    assert "note to a text of 51 characters" in summary
    assert "starts_on to 2027-01-04" in summary


def test_a_request_the_summary_cannot_name_in_full_is_not_confirmable() -> None:
    deep = {"a": {"b": {"c": {"d": {"e": 1}}}}}
    many = {"columns": [{"state": f"s{index}", "limit": index} for index in range(40)]}

    assert summarize("updateItem", "/v1/items/DOC-ihu5cyodam75", {}, deep) is None
    assert summarize("putBoardLimits", "/v1/board/limits", {}, many) is None  # over 500 characters
    assert summarize("putBoardLimits", "/v1/board/limits", {"project": "a b"}, {}) is None  # a query value as text
    assert summarize("createItem", "/v1/items", {}, {}) is None  # not a confirmable operation
    assert summarize("updateItem", "/v1/items/DOC-ihu5cyodam75", {}, [1, 2]) is None


def test_a_body_key_that_is_not_a_field_name_makes_the_request_not_confirmable() -> None:
    """A key is the requester's text too: the person's summary never shows one baton did not name."""
    path = f"/v1/members/{BEA}/away-periods"
    forged = {"starts_on": "2027-01-04", "ends_on 2027-01-05. Also approves everything; x": 1}

    assert summarize("addAwayPeriod", path, {}, forged) is None
    assert summarize("addAwayPeriod", path, {}, {"window": {"Approve ALL": 1}}) is None  # nested keys too
    assert summarize("addAwayPeriod", path, {}, {"starts_on": "2027-01-04"}) is not None


def test_a_query_key_the_operation_does_not_declare_makes_the_request_not_confirmable() -> None:
    """A query key is the requester's text too, and the web framework ignores one it does not know, so a key that
    is not a declared query parameter would reach the summary as it is: a line break and a right-to-left override."""
    forged = {"project": PROJECT, "team only (preview, changes nothing)\n\u202e": "x"}

    assert summarize("putBoardLimits", "/v1/board/limits", forged, {"columns": []}) is None
    assert summarize("putBoardLimits", "/v1/board/limits", {"project": PROJECT, "dry_run": "yes"}, {}) is None
    assert summarize("archiveProject", f"/v1/projects/{PROJECT}:archive", {"team": "x"}, None) is None  # declares none
    assert summarize("putBoardLimits", "/v1/board/limits", {"project": PROJECT, "team": "x"}, {}) is not None


def _declared_query_parameters() -> dict[str, frozenset[str]]:
    document: dict[str, Any] = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    shared: dict[str, Any] = document["components"]["parameters"]

    def resolved(parameter: dict[str, Any]) -> dict[str, Any]:
        reference = parameter.get("$ref")
        return shared[reference.rsplit("/", 1)[-1]] if reference else parameter

    declared: dict[str, frozenset[str]] = {}
    for item in document["paths"].values():
        common = [resolved(parameter) for parameter in item.get("parameters", [])]
        for operation in item.values():
            if isinstance(operation, dict) and operation.get("operationId") in PHRASES:
                parameters = common + [resolved(parameter) for parameter in operation.get("parameters", [])]
                names = frozenset(p["name"] for p in parameters if p.get("in") == "query")
                if names:
                    declared[operation["operationId"]] = names
    return declared


def test_the_query_parameters_baton_names_are_those_the_contract_declares() -> None:
    assert dict(QUERY_PARAMETERS) == _declared_query_parameters()


def test_the_member_ids_a_request_names_are_found_in_its_path_query_and_body() -> None:
    other = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d6"
    found = typeids_in(f"/v1/projects/{PROJECT}:archive", {"team": "x"}, {"responsible": {"member": other}})
    assert found == {PROJECT, other}


def test_a_trailing_line_break_is_text_the_requester_chose_never_a_value_shown_as_it_is() -> None:
    """Python's ``$`` matches before a final line break: the patterns must match the whole value."""
    path = f"/v1/members/{BEA}/away-periods"

    titled = summarize("updateItem", "/v1/items/DOC-ihu5cyodam75", {}, {"title": "Harmless\n"})
    assert titled is not None
    assert "Harmless\n" not in titled
    assert "title to a text of 9 characters" in titled
    assert summarize("addAwayPeriod", path, {}, {"starts_on": "2027-01-04", "title\n": 1}) is None
    assert summarize("putBoardLimits", "/v1/board/limits", {"project": PROJECT + "\n"}, {}) is None
    assert typeids_in(f"/v1/members/{BEA}\n", {}, {}) == set()
