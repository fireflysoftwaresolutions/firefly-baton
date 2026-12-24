"""Which tool calls refuse a viewer of the project (ADR 0048), marked on the call's principal as REST marks a request.

At REST the authentication filter marks every request whose operation's ``x-baton-authorization.viewer`` is
``refused`` (``Principal.viewer_refused``), and ``ProjectAccess.require`` answers 403 to a viewer there whatever role
the handler asks for. A tool call runs the operations its tool names in ``x-baton.rest_operations``
(contracts/mcp-tools.json); it is marked the same way, by the operation it runs:

- a tool whose arguments do not pick the operation is marked when any of its operations refuses viewers, so a tool
  that mixes stances without a chooser fails closed;
- ``baton_handoff_respond``, ``baton_answer`` and ``baton_take_answer`` run one of several operations, and only some
  refuse a viewer (a viewer may still decline or withdraw): their arguments pick the operation, as the tool
  functions read them.

Contract tests keep ``REFUSED_OPERATIONS`` equal to the tools' operations that openapi.yaml marks ``refused``, and
``CHOSEN_BY_ARGUMENTS`` equal to the tools that mix a refused operation with others.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from typing import Any

from baton_server.integration.mcp.catalog import ToolSpec
from baton_server.shared.kernel.principal import Principal

REFUSED_OPERATIONS: frozenset[str] = frozenset(
    {
        "acceptHandoff",
        "acknowledgeHandoff",
        "addCorpusEntry",
        "answerRequest",
        "applyDistribution",
        "assignItem",
        "assignStep",
        "carryRun",
        "createClaim",
        "createDecision",
        "createHandoff",
        "createItem",
        "createLesson",
        "createPlan",
        "createRequest",
        "decide",
        "moveItem",
        "postCheckpoint",
        "postStatusBlock",
        "recordCheck",
        "recordFinding",
        "recordResult",
        "recurLesson",
        "renewClaim",
        "renewItemLock",
        "resumeStep",
        "startActivity",
        "startPlaybookRun",
        "takeItem",
        "takeStep",
        "transitionActivity",
        "transitionItem",
        "transitionStep",
        "updateItem",
    }
)


def _handoff_response(arguments: Mapping[str, Any]) -> str:
    return {
        "acknowledge": "acknowledgeHandoff",
        "accept": "acceptHandoff",
        "decline": "declineHandoff",
    }.get(str(arguments.get("action")), "withdrawHandoff")


def _answer(arguments: Mapping[str, Any]) -> str:
    if arguments.get("decision") is not None:
        return "decide"
    return "declineRequest" if arguments.get("decline") is True else "answerRequest"


def _take_answer(arguments: Mapping[str, Any]) -> str:
    return "answerRequest" if arguments.get("accept") is True else "declineRequest"


CHOSEN_BY_ARGUMENTS: Mapping[str, Callable[[Mapping[str, Any]], str]] = {
    "baton_handoff_respond": _handoff_response,
    "baton_answer": _answer,
    "baton_take_answer": _take_answer,
}


def operation_of(spec: ToolSpec, arguments: Mapping[str, Any]) -> str:
    """The operation a call of ``spec`` runs with ``arguments``: the one its arguments pick, else the tool's first."""
    choose = CHOSEN_BY_ARGUMENTS.get(spec.name)
    return choose(arguments) if choose is not None else spec.rest_operations[0]


def refuses_viewers(spec: ToolSpec, arguments: Mapping[str, Any]) -> bool:
    if spec.name in CHOSEN_BY_ARGUMENTS:
        return operation_of(spec, arguments) in REFUSED_OPERATIONS
    return any(operation in REFUSED_OPERATIONS for operation in spec.rest_operations)


def marked(principal: Principal, spec: ToolSpec, arguments: Mapping[str, Any]) -> Principal:
    """The caller as the call's operation sees it: marked ``viewer_refused`` when that operation refuses viewers."""
    if refuses_viewers(spec, arguments):
        return dataclasses.replace(principal, viewer_refused=True)
    return principal
