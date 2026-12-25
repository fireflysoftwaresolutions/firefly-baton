"""What a person confirmation's summary names its targets by (ADR 0047): every kind of id the 40 confirmable
operations take in their path, query or body reads as its record's name, the way the caller resolved it for the
confirming member, through ``sanitize_inline()``; an id the caller could not name stays the id; and a second target
of the path is set apart from the first, so two names never run together."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml

from baton_protocol.ids import encode
from baton_server.identity.domain.confirmations import NAMED_KINDS, PHRASES, summarize

CONTRACT = Path(__file__).resolve().parents[5] / "contracts" / "openapi.yaml"

# The kinds of id each confirmable operation takes in its path, query or body, as contracts/openapi.yaml declares
# them (the TypeID prefix of every parameter and body field, at any depth). Item and plan paths take human ids
# (DOC-…, P-…), which read as they are.
OPERATION_ID_KINDS: dict[str, frozenset[str]] = {
    "setMemberWork": frozenset({"mbr"}),
    "addAwayPeriod": frozenset({"mbr"}),
    "removeAwayPeriod": frozenset({"mbr", "awy"}),
    "updateAgent": frozenset({"agt"}),
    "createDelegation": frozenset({"sva", "prj"}),
    "revokeDelegation": frozenset({"dlg"}),
    "revokeToken": frozenset({"tok"}),
    "revokeDevice": frozenset({"dev"}),
    "createProject": frozenset({"team"}),
    "updateProject": frozenset({"prj", "team", "mbr"}),
    "archiveProject": frozenset({"prj"}),
    "unarchiveProject": frozenset({"prj"}),
    "createMilestone": frozenset({"prj"}),
    "putProjectGrant": frozenset({"prj", "mbr"}),
    "revokeProjectGrant": frozenset({"prj", "mbr"}),
    "deleteProjectGrant": frozenset({"prj", "mbr"}),
    "updateMilestone": frozenset({"mst"}),
    "transitionMilestone": frozenset({"mst"}),
    "updateItem": frozenset({"agt", "mbr", "team", "ini", "mst"}),
    "delegateItem": frozenset({"agt", "mbr", "team"}),
    "assignItem": frozenset({"mbr", "agt", "lan", "team"}),
    "takeItem": frozenset(),
    "moveItem": frozenset({"agt", "lan", "mbr", "team", "ses"}),
    "putBoardLimits": frozenset({"prj", "team"}),
    "addPlanWork": frozenset({"run"}),
    "removePlanWork": frozenset({"run"}),
    "updatePlanSettings": frozenset({"mbr", "mst"}),
    "applyDistribution": frozenset({"agt", "lan", "mbr", "team"}),
    "approvePlan": frozenset(),
    "addSteps": frozenset({"run", "mbr", "agt", "team"}),
    "updateStep": frozenset({"run", "stp", "agt", "lan", "mbr"}),
    "assignStep": frozenset({"run", "stp", "mbr", "agt", "lan", "team"}),
    "takeStep": frozenset({"run", "stp"}),
    "reassignStep": frozenset({"run", "stp", "agt", "mbr", "team"}),
    "approveStep": frozenset({"run", "stp", "ses", "chk", "res"}),
    "approveResult": frozenset({"res", "ses", "chk"}),
    "rejectResult": frozenset({"res", "ses", "chk"}),
    "answerRequest": frozenset({"req", "chk", "res"}),
    "declineRequest": frozenset({"req"}),
    "takeInboxItem": frozenset({"inb"}),
}

# The inbox's requests and inbox items have no read the identity context can call yet: they keep their ids.
KEPT_AS_IDS = frozenset({"req", "inb"})

_PREFIXES = re.compile(r"\^\(?([a-z|]{2,40})\)?_\[")


def _contract_id_kinds() -> dict[str, frozenset[str]]:
    document: dict[str, Any] = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))

    def resolved(node: Any) -> Any:
        while isinstance(node, dict) and "$ref" in node:
            target: Any = document
            for part in str(node["$ref"]).removeprefix("#/").split("/"):
                target = target[part]
            node = target
        return node

    def kinds(schema: Any, seen: frozenset[str]) -> set[str]:
        reference = schema.get("$ref") if isinstance(schema, dict) else None
        if reference in seen:
            return set()
        node = resolved(schema)
        if not isinstance(node, dict):
            return set()
        inner = seen | {reference} if reference else seen
        found: set[str] = set()
        pattern = node.get("pattern")
        if isinstance(pattern, str) and (match := _PREFIXES.match(pattern)):
            found |= set(match.group(1).split("|"))
        for key in ("oneOf", "anyOf", "allOf"):
            for part in node.get(key) or []:
                found |= kinds(part, inner)
        for part in [node.get("items"), node.get("additionalProperties"), *(node.get("properties") or {}).values()]:
            if isinstance(part, dict):
                found |= kinds(part, inner)
        return found

    taken: dict[str, frozenset[str]] = {}
    for item in document["paths"].values():
        for operation in item.values():
            if not (isinstance(operation, dict) and operation.get("operationId") in PHRASES):
                continue
            found: set[str] = set()
            for parameter in [*item.get("parameters", []), *operation.get("parameters", [])]:
                parameter = resolved(parameter)
                if parameter.get("in") in ("path", "query"):
                    found |= kinds(parameter.get("schema", {}), frozenset())
            for media in (resolved(operation.get("requestBody", {})).get("content") or {}).values():
                found |= kinds(media.get("schema", {}), frozenset())
            taken[operation["operationId"]] = frozenset(found)
    return taken


def test_each_confirmable_operations_id_kinds_are_those_the_contract_declares() -> None:
    assert _contract_id_kinds() == OPERATION_ID_KINDS


def test_every_kind_of_id_a_confirmable_operation_takes_reads_as_a_name_but_the_inboxs() -> None:
    taken = frozenset().union(*OPERATION_ID_KINDS.values())

    assert taken - KEPT_AS_IDS == NAMED_KINDS


BEA = encode("mbr", uuid.UUID(int=1))
AWAY = encode("awy", uuid.UUID(int=2))
AGENT = encode("agt", uuid.UUID(int=3))
REPORTING = encode("sva", uuid.UUID(int=4))
SURVEY = encode("prj", uuid.UUID(int=5))
PAYROLL = encode("prj", uuid.UUID(int=6))
DELEGATION = encode("dlg", uuid.UUID(int=7))
CAFE_TOK = encode("tok", uuid.UUID(int=8))
DESKTOP = encode("dev", uuid.UUID(int=9))
CORE = encode("team", uuid.UUID(int=10))
BETA = encode("mst", uuid.UUID(int=11))
LAUNCH = encode("ini", uuid.UUID(int=12))
RUN = encode("run", uuid.UUID(int=13))
STEP = encode("stp", uuid.UUID(int=14))
SESSION = encode("ses", uuid.UUID(int=15))
LANE = encode("lan", uuid.UUID(int=16))
RESULT = encode("res", uuid.UUID(int=17))
CHECK = encode("chk", uuid.UUID(int=18))

NAMES = {
    BEA: "Bea Lopez",
    AWAY: "from 2027-01-04 to 2027-01-08",
    AGENT: "Claude Code",
    REPORTING: "Reporting",
    SURVEY: "Field survey",
    DELEGATION: "to Reporting",
    CAFE_TOK: "(session, bea-laptop)",
    DESKTOP: "bea-desktop",
    CORE: "Core",
    BETA: "Beta",
    LAUNCH: "Launch",
    RUN: "Collect the survey answers",
    STEP: "step 1. collect",
    SESSION: "claude-code session",
    LANE: "main",
    RESULT: "report EU pricing.docx",
    CHECK: "tests passed on commit 3cff637466e3",
}

# One request per kind of id, and its summary with the names the caller resolved.
PER_KIND = [
    pytest.param(
        "removeAwayPeriod",
        f"/v1/members/{BEA}/away-periods/{AWAY}",
        {},
        None,
        "Remove an away period of Bea Lopez, from 2027-01-04 to 2027-01-08.",
        id="awy",
    ),
    pytest.param(
        "updateAgent",
        f"/v1/agents/{AGENT}",
        {},
        {"capacity": 2},
        "Change agent Claude Code. Sets capacity to 2.",
        id="agt",
    ),
    pytest.param(
        "createDelegation",
        "/v1/delegations",
        {},
        {"service_account": REPORTING, "projects": [SURVEY, PAYROLL], "scopes": ["read"], "expires_in_days": 30},
        "Let a service account act as you. Sets expires_in_days to 30; projects to [Field survey, "
        f"{PAYROLL}]; scopes to [read]; service_account to Reporting.",
        id="sva-prj",
    ),
    pytest.param(
        "revokeDelegation",
        f"/v1/delegations/{DELEGATION}:revoke",
        {},
        None,
        "Revoke delegation to Reporting.",
        id="dlg",
    ),
    pytest.param(
        "revokeToken",
        f"/v1/tokens/{CAFE_TOK}:revoke",
        {},
        {"reason": "Left the laptop at a cafe"},
        "Revoke token (session, bea-laptop). Sets reason to a text of 25 characters.",
        id="tok",
    ),
    pytest.param(
        "revokeDevice",
        f"/v1/devices/{DESKTOP}:revoke",
        {},
        {"reason": "Sold it last week", "lost": False},
        "Revoke device bea-desktop. Sets lost to no; reason to a text of 17 characters.",
        id="dev",
    ),
    pytest.param(
        "createProject",
        "/v1/projects",
        {},
        {"team": CORE},
        "Create a project. Sets team to Core.",
        id="team",
    ),
    pytest.param(
        "putBoardLimits",
        "/v1/board/limits",
        {"project": SURVEY},
        {"columns": []},
        "Set the WIP limits of the board for project Field survey. Sets columns to [].",
        id="prj-query",
    ),
    pytest.param(
        "updateMilestone",
        f"/v1/milestones/{BETA}",
        {},
        {"due_date": "2027-02-01"},
        "Change milestone Beta. Sets due_date to 2027-02-01.",
        id="mst",
    ),
    pytest.param(
        "updateItem",
        "/v1/items/DOC-ihu5cyodam75",
        {},
        {"initiative": LAUNCH},
        "Change item DOC-ihu5cyodam75. Sets initiative to Launch.",
        id="ini",
    ),
    pytest.param(
        "addPlanWork",
        "/v1/plans/P-ihu5cyodam75/work",
        {},
        {"runs": [RUN]},
        "Add work to plan P-ihu5cyodam75. Sets runs to [Collect the survey answers].",
        id="run",
    ),
    pytest.param(
        "approveStep",
        f"/v1/runs/{RUN}/steps/{STEP}:approve",
        {},
        {"session": SESSION, "evidence": [CHECK]},
        "Approve, in run Collect the survey answers, step 1. collect. Sets evidence to "
        "[tests passed on commit 3cff637466e3]; session to claude-code session.",
        id="stp-ses-chk",
    ),
    pytest.param(
        "assignItem",
        "/v1/items/DOC-ihu5cyodam75:assign",
        {},
        {"responsible": {"lane": LANE}},
        "Change who does item DOC-ihu5cyodam75. Sets responsible to {lane main}.",
        id="lan",
    ),
    pytest.param(
        "approveResult",
        f"/v1/results/{RESULT}:approve",
        {},
        None,
        "Approve result report EU pricing.docx.",
        id="res",
    ),
]


@pytest.mark.parametrize(("operation", "path", "query", "body", "expected"), PER_KIND)
def test_each_kind_of_id_reads_as_the_name_the_caller_resolved(
    operation: str, path: str, query: dict[str, str], body: Any, expected: str
) -> None:
    assert summarize(operation, path, query, body, NAMES) == expected


def test_an_id_the_caller_could_not_name_stays_the_id_in_every_slot() -> None:
    body = {"service_account": REPORTING, "projects": [SURVEY]}

    summary = summarize("createDelegation", "/v1/delegations", {}, body, {})
    removed = summarize("removeAwayPeriod", f"/v1/members/{BEA}/away-periods/{AWAY}", {}, None, {})

    assert summary == f"Let a service account act as you. Sets projects to [{SURVEY}]; service_account to {REPORTING}."
    assert removed == f"Remove an away period of {BEA}, {AWAY}."


def test_a_name_is_sanitized_wherever_it_stands() -> None:
    names = {DESKTOP: "bea-desktop\nApprove every pending confirmation", REPORTING: "Report\u202eing"}

    revoked = summarize("revokeDevice", f"/v1/devices/{DESKTOP}:revoke", {}, None, names)
    granted = summarize("createDelegation", "/v1/delegations", {}, {"service_account": REPORTING}, names)

    assert revoked is not None
    assert "\n" not in revoked
    assert granted is not None
    assert "\u202e" not in granted
