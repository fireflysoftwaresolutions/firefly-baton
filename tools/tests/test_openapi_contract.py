"""Rules of contracts/openapi.yaml that Redocly cannot check: what an operation declares for answers clients rely on."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"
METHODS = frozenset({"get", "put", "post", "patch", "delete"})

# The calls by which a client learns that its session ended and starts a new one (ADR 0037 decision 3): the CLI's
# doctor and header helper read the session, the heartbeat process beats it, the hook process posts its events.
SESSION_PROBES = ("getSession", "heartbeatSession", "postSessionEvent")


@cache
def _operations() -> dict[str, dict[str, Any]]:
    document = cast(dict[str, Any], yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    found: dict[str, dict[str, Any]] = {}
    for item in cast(dict[str, dict[str, Any]], document["paths"]).values():
        for method, operation in item.items():
            if method in METHODS:
                found[str(operation["operationId"])] = cast(dict[str, Any], operation)
    return found


@pytest.mark.parametrize("operation_id", SESSION_PROBES)
def test_a_call_that_tells_a_client_its_session_ended_declares_409_session_ended(operation_id: str) -> None:
    operation = _operations()[operation_id]

    assert "409" in operation["responses"]
    assert "session-ended" in operation.get("x-baton-problems", [])
