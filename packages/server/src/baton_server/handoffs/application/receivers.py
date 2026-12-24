"""Who a pending handoff goes to, for coordination's conflicts on the claims it carries (``Conflict.carried_by``).

A claim a pending handoff carries waits for the handoff's receiver, so a conflict on it names the handoff and that
receiver as ``Handoff.receiver`` names it: a team by its name, every other kind (a session, a member, the sender's
next session, an agent) by its member's display name. A handoff of a project the reader may not see names no
receiver, as its body would not be shown to that reader (D185).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping

from pyfly.container import service

from baton_server.coordination.application.api import HandoffReceivers
from baton_server.handoffs.application.ports import HandoffRepository, People, Projects
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import References


@service
class HandoffReceiverNames(HandoffReceivers):
    def __init__(self, handoffs: HandoffRepository, references: References, people: People, projects: Projects) -> None:
        self._handoffs = handoffs
        self._references = references
        self._people = people
        self._projects = projects

    async def receivers(
        self, principal: Principal, handoff_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str | None]:
        org_id = principal.org_id
        found = [h for h in [await self._handoffs.get(org_id, i) for i in dict.fromkeys(handoff_ids)] if h is not None]
        if not found:
            return {}
        visible = await self._projects.visible_projects(principal)
        teams = await self._people.team_names(org_id, {h.receiver.team_id for h in found if h.receiver.team_id})
        book = await self._references.book(
            org_id, members=[h.receiver.member_id for h in found if h.receiver.member_id is not None]
        )
        names: dict[uuid.UUID, str | None] = {}
        for handoff in found:
            receiver = handoff.receiver
            name: str | None = None
            if handoff.project_id is None or handoff.project_id in visible:
                if receiver.team_id is not None:
                    name = teams.get(receiver.team_id) or None
                else:
                    member = book.member(receiver.member_id)
                    name = str(member["display_name"]) if member and member.get("display_name") else None
            names[handoff.id] = name
        return names
