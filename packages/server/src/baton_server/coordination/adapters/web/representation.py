"""Coordination's contract bodies for the web adapter and the MCP tools: the renderers of
``coordination.application.bodies``, under the name the adapters import."""

from baton_server.coordination.application.bodies import (
    check_body,
    claim_body,
    claims_body,
    claims_map_body,
    conflict_body,
    outcome_body,
    page_body,
    resource_body,
    seconds,
)

__all__ = [
    "check_body",
    "claim_body",
    "claims_body",
    "claims_map_body",
    "conflict_body",
    "outcome_body",
    "page_body",
    "resource_body",
    "seconds",
]
