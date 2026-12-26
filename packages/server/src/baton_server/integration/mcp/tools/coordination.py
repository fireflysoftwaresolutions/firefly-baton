"""Claims and checks (contracts/mcp.md: ``baton_claim``, ``baton_renew``, ``baton_release``, ``baton_check``).

Each tool sends the command or query of its REST operation (``createClaim``, ``renewClaim``, ``releaseClaim``,
``checkPaths`` without ``auto_claim``), built by the coordination controller's own functions from the same body
models, so a denial is the same 409 ``claim-conflict`` (or ``queue-full``) problem with its conflicts. A claim made
here is ``created_via: mcp`` and acts in the resolved session.

The text part of a claim outcome and of a check is the ``text`` coordination wrote for agents from its own
templates (the same as the hook answers); renewals and releases get baton's sentence about the claim.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

from pyfly.container import component

from baton_server.coordination.adapters.web.controller import (
    check_spec,
    claim_answer,
    claim_spec,
    outcome_answer,
)
from baton_server.coordination.adapters.web.models import CheckRequestBody, ClaimRequestBody, ClaimTokenBody
from baton_server.coordination.adapters.web.representation import check_body
from baton_server.coordination.application.commands import CheckPaths, ReleaseClaim, RenewClaim, RequestClaim
from baton_server.coordination.domain.claims import Mode
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name, resource_label, source_label, until
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.support import model, present

CREATED_VIA = "mcp"


def claim_line(claim: Mapping[str, Any]) -> str:
    return f"claim {name(claim.get('id'))} on {resource_label(claim)}{source_label(claim)} ({name(claim.get('mode'))})"


def agent_text(body: Mapping[str, Any], budget: int) -> str:
    """The agent text coordination built for an outcome or a check, kept within the tool's budget."""
    return Lines(budget).extend(str(body.get("text") or "").split("\n")).text()


@component
class CoordinationTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_claim": self.claim,
            "baton_renew": self.renew,
            "baton_release": self.release,
            "baton_check": self.check,
        }

    async def claim(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        body = model(
            ClaimRequestBody,
            present(
                {
                    "resource": call.get("resource"),
                    "mode": call.get("mode"),
                    "reason": call.get("reason"),
                    "wait": call.get("wait"),
                    "wait_minutes": call.get("wait_minutes"),
                }
            ),
        )
        spec, item = claim_spec(
            body.resource,
            "/resource",
            mode=Mode(body.mode),
            reason=body.reason,
            wait=body.wait,
            wait_time=dt.timedelta(minutes=body.wait_minutes) if body.wait_minutes is not None else None,
            created_via=CREATED_VIA,
            session_id=session,
            lane_id=None,
        )
        outcome = await self._kit.send(call, RequestClaim(call.principal, spec, item), outcome_answer)
        return ToolAnswer(outcome, agent_text(outcome, call.spec.text_budget), position_meta())

    async def renew(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        token = model(ClaimTokenBody, {"fencing_token": call.get("fencing_token")})
        command = RenewClaim(call.principal, call.required_id("claim", "clm"), token.fencing_token)
        claim = await self._kit.send(call, command, claim_answer)
        text = f"Renewed {claim_line(claim)}: held {until(claim.get('lease_end'))}."
        return ToolAnswer(claim, text, position_meta())

    async def release(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        token = model(ClaimTokenBody, {"fencing_token": call.get("fencing_token")})
        command = ReleaseClaim(call.principal, call.required_id("claim", "clm"), token.fencing_token)
        claim = await self._kit.send(call, command, claim_answer)
        lines = Lines(call.spec.text_budget).add(f"Released {claim_line(claim)}.")
        if claim.get("successor"):
            lines.add(f"The next waiter now holds it: claim {name(claim['successor'])}.")
        return ToolAnswer(claim, lines.text(), position_meta())

    async def check(self, call: ToolCall) -> ToolAnswer:
        body = model(
            CheckRequestBody,
            present(
                {
                    "paths": call.get("paths"),
                    "branch": call.get("branch"),
                    "mode": call.get("mode"),
                    "project": call.get("project"),
                }
            ),
        )
        answer = await self._kit.ask(CheckPaths(call.principal, check_spec(call.principal, body)))
        result = check_body(answer)
        return ToolAnswer(result, agent_text(result, call.spec.text_budget), position_meta())
