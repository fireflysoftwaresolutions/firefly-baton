"""Every read of state the contract gives ``as_of`` answers it, or waits in :data:`WAITING` (ADR 0036, R51).

A read answers ``as_of`` when its handler takes the ``as_of`` parameter and reads through ``StateReads``; a read that
does not refuses a request sent with ``as_of`` (422 on ``/query/as_of``, ``shared.web.as_of``), so no past question
gets a present answer. :data:`WAITING` names the reads that still refuse it: it only shrinks. A new read that takes
the contract's ``AsOf`` and does not answer it fails here, and so does a read that answers it while still listed.
"""

import inspect
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import yaml

from baton_server.shared.web.as_of import answers_as_of
from packages.server.tests.web.test_contract import _modules

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"
AS_OF = "#/components/parameters/AsOf"
_PARAMETER = re.compile(r"\{[^}]+\}")

WAITING: frozenset[str] = frozenset(
    {
        "getActivity",
        "getDecision",
        "getDeliveryPolicy",
        "getDevice",
        "getFinding",
        "getImport",
        "getInitiative",
        "getInitiativeDeliveryPolicy",
        "getItemType",
        "getLesson",
        "getNote",
        "getPlan",
        "getPlaybook",
        "getPolicyDefaults",
        "getPresence",
        "getProjectPolicy",
        "getResult",
        "getRun",
        "getSchemaVersion",
        "listActivities",
        "listAgents",
        "listBindings",
        "listChildren",
        "listComments",
        "listCorpusEntries",
        "listDecisions",
        "listDelegations",
        "listDependencies",
        "listDevices",
        "listDocumentAliases",
        "listFindings",
        "listImports",
        "listInbox",
        "listInitiatives",
        "listInvitations",
        "listItemChangelog",
        "listItemTypes",
        "listItems",
        "listLabels",
        "listLessons",
        "listPlanAnchors",
        "listPlanRevisions",
        "listPlans",
        "listPlaybooks",
        "listPolicyVersions",
        "listProjectGrants",
        "listProjects",
        "listResults",
        "listRunMessages",
        "listRuns",
        "listSchemaVersions",
        "listSchemas",
        "listServiceAccounts",
        "listSessionLog",
        "listSessions",
        "listTokens",
        "previewDistribution",
        "reportOverview",
        "reportProject",
        "reportStandup",
        "reportWho",
        "resolveProject",
        "walkTrace",
    }
)
"""The contract's reads that take ``AsOf`` and refuse it until their contexts read their tables as of a moment."""


def _shape(path: str) -> str:
    return _PARAMETER.sub("{}", path)


def taking_as_of() -> dict[str, str]:
    """The contract's ``GET`` operations that take ``AsOf``, by path shape: their operation ids."""
    document = cast("Mapping[str, Any]", yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    found: dict[str, str] = {}
    for path, item in cast("Mapping[str, Mapping[str, Any]]", document["paths"]).items():
        operation = item.get("get")
        if operation is None:
            continue
        references = [p.get("$ref") for p in operation.get("parameters", []) if isinstance(p, Mapping)]
        if AS_OF in references:
            found[_shape(path)] = operation["operationId"]
    return found


def answering() -> dict[str, bool]:
    """Each served ``GET`` route by path shape: whether its handler answers ``as_of``."""
    found: dict[str, bool] = {}
    for module in _modules():
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or getattr(cls, "__pyfly_stereotype__", "") != "rest_controller":
                continue
            base = str(getattr(cls, "__pyfly_request_mapping__", ""))
            for name, function in inspect.getmembers(cls, inspect.isfunction):
                mapping = getattr(function, "__pyfly_mapping__", None)
                if mapping is None or str(mapping["method"]).upper() != "GET":
                    continue
                route = f"{module.__name__}.{cls.__qualname__}.{name}"
                found[_shape(base + str(mapping["path"]))] = answers_as_of(route)
    return found


def test_every_read_the_contract_gives_as_of_answers_it_or_waits_for_its_context() -> None:
    served = answering()
    refusing = {operation for shape, operation in taking_as_of().items() if served.get(shape) is False}
    assert sorted(refusing - WAITING) == [], "a read takes the contract's AsOf and does not answer it"
    assert sorted(WAITING - refusing) == [], "a read answers as_of now: take it out of WAITING"


def test_the_guard_reads_a_handlers_parameters_and_leaves_other_routes_alone() -> None:
    assert answers_as_of("baton_server.journal.adapters.web.controller.JournalController.list_journal_entries")
    assert not answers_as_of("baton_server.identity.adapters.web.auth.AuthController.get_me")
    assert answers_as_of("starlette.routing.not_a_controller")
