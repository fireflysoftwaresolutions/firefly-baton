"""The ``project`` argument of the tools: a ``prj_`` id or a project key (``acme/payments``), as the resources'
``{project}`` takes either (contracts/mcp.md "Resources").

A key is resolved by portfolio's ``resolveProject`` for the caller; a key of a project the caller may not see
answers ``not-found`` exactly like an unknown key (R1.5). A ``prj_`` id that is not one answers 422 ``validation``
with the argument's pointer, as a REST query parameter does; a project the caller may not see answers like an
unknown one in the handler.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, cast

from baton_protocol.ids import decode
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.tools.kit import ToolKit
from baton_server.portfolio.application.commands import ResolveProject
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.web.representation import body_id

ID_PREFIX = "prj_"


async def project_of(kit: ToolKit, principal: Any, value: str | None, pointer: str) -> uuid.UUID | None:
    """The project ``value`` names (an id or a key), or None when it is absent."""
    if value is None:
        return None
    if value.startswith(ID_PREFIX):
        return body_id(value, "prj", pointer)
    resolution = cast("Mapping[str, Any]", await kit.ask(ResolveProject(principal, key=value)))
    project = resolution.get("project")
    if not isinstance(project, Mapping):
        raise NotFound("project")
    return decode(str(cast("Mapping[str, Any]", project)["id"]), "prj")


async def project_id(kit: ToolKit, call: ToolCall, key: str = "project") -> uuid.UUID | None:
    return await project_of(kit, call.principal, call.text(key), f"/{key}")


async def required_project(kit: ToolKit, call: ToolCall, key: str = "project") -> uuid.UUID:
    found = await project_id(kit, call, key)
    if found is None:  # the input schema requires it
        raise KeyError(key)
    return found
