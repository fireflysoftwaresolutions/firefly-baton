"""The ``project`` argument of the read tools: a ``prj_`` id, as the REST operations take it.

A ``prj_`` id that is not one answers 422 ``validation`` with the argument's pointer, as a REST query parameter
does; a project the caller may not see answers like an unknown one in the handler (R1.5).
"""

from __future__ import annotations

import uuid

from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.tools.kit import ToolKit
from baton_server.shared.web.representation import body_id


async def project_id(kit: ToolKit, call: ToolCall, key: str = "project") -> uuid.UUID | None:
    return body_id(call.text(key), "prj", f"/{key}")
