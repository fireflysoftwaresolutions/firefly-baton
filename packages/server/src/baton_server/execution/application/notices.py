"""Session notices that keep ids instead of names (D812), and the overlap notices a grant writes (R10.3, AC-140).

``OverlapNotices`` reacts to coordination's ``ClaimGranted`` in the grant's unit: one ``claim_overlap`` notice for
every session live at that moment in the claim's project on its source, of a member other than the holder, on a branch
the claim covers (the briefing's rule) or on none, written as one statement. The row keeps the claim, the holder's
member id, the project and the scope; the holder's name is read when the notice is taken.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Mapping, Sequence

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import ClaimGranted, ItemLockChanged
from baton_server.execution.application.ports import (
    IdentityGateway,
    ItemDirectory,
    NoticeQueue,
    ProjectResolver,
    SessionRepository,
)
from baton_server.execution.domain.work import Notice
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.shared.kernel.text import sanitize_inline

OVERLAP = "claim_overlap"
OBSERVED = "conflict_observed"
QUEUE_GRANT = "granted_from_queue"
SOMEONE = "another member"
"""Who a notice names when identity knows no such member."""
OBSERVED_SLOT = 60
"""Each of the two slots of a watch's notice, so its words fit the inbox's 200 characters too."""
_PEOPLE = ("holder", "observer")


def overlap_text(holder: str, scope: str) -> str:
    """``since your last turn: Ben claimed src/api/**``: baton's words, the holder's name and the scope cleaned
    inline into their slots, never the claim's reason (R10.3, R6.3)."""
    return f"since your last turn: {sanitize_inline(holder) or SOMEONE} claimed {sanitize_inline(scope)}"


def queue_grant_text(resource: str | None) -> str:
    """A grant from the queue names what the waiting session now holds (AC-51), the resource cleaned inline; a grant
    whose resource is unknown keeps baton's plain words."""
    text = "baton: your waiting claim was granted from the queue"
    return f"{text}; granted: {sanitize_inline(resource)}" if resource else text


def observed_text(observer: str, listed: str) -> str:
    """The holder's notice and inbox line of a watched save: who saved what inside their claim (D446)."""
    who = sanitize_inline(observer, OBSERVED_SLOT) or SOMEONE
    return f"baton: {who} saved {sanitize_inline(listed, OBSERVED_SLOT)} inside your claim (seen by baton watch)"


async def rendered(
    org_id: uuid.UUID,
    notices: Sequence[Notice],
    *,
    member_id: uuid.UUID | None,
    identity: IdentityGateway,
    projects: ProjectResolver,
) -> list[Notice]:
    """The taken notices worded for the session: one that keeps ids names each person as identity names them now (a
    pseudonym after an erasure, D812), in one read of the names; an overlap notice is left out once the session's
    member (``member_id``) holds no role in the claim's project, one read per project. The others as they are."""
    people = {uuid.UUID(facts[key]) for facts in _kept(notices) for key in _PEOPLE if key in facts}
    found = await identity.members(org_id, people) if people else {}
    names = {member: summary.display_name for member, summary in found.items()}
    member_in: set[str] = set()
    for project in sorted({facts["project"] for facts in _kept(notices, OVERLAP)}):
        among = [member_id] if member_id is not None else []
        if among and await projects.members_with_role(org_id, uuid.UUID(project), ProjectRole.VIEWER, among=among):
            member_in.add(project)
    worded: list[Notice] = []
    for notice in notices:
        facts = notice.facts
        if facts is None:
            worded.append(notice)
        elif notice.kind != OVERLAP or facts["project"] in member_in:
            worded.append(dataclasses.replace(notice, summary=_text(notice.kind, facts, names)[:300]))
    return worded


def _kept(notices: Sequence[Notice], kind: str | None = None) -> list[Mapping[str, str]]:
    return [n.facts for n in notices if n.facts is not None and (kind is None or n.kind == kind)]


def _text(kind: str, facts: Mapping[str, str], names: Mapping[uuid.UUID, str]) -> str:
    def name(key: str) -> str:
        return names.get(uuid.UUID(facts[key]), SOMEONE)

    if kind == OVERLAP:
        return overlap_text(name("holder"), facts["scope"])
    if kind == OBSERVED:
        return observed_text(name("observer"), facts["listed"])
    return queue_grant_text(facts.get("resource"))


@service
class OverlapNotices:
    def __init__(self, notices: NoticeQueue) -> None:
        self._notices = notices

    @app_event_listener
    async def on_claim_granted(self, fact: ClaimGranted) -> None:
        branches: list[str] | None = None
        if not fact.every_branch:
            seen = await self._notices.live_branches(
                fact.org_id, fact.project_id, fact.source_id, besides_member=fact.holder_member_id
            )
            branches = [branch for branch in seen if fact.covers_branch(branch)]
        await self._notices.add_overlaps(
            fact.org_id,
            project_id=fact.project_id,
            source_id=fact.source_id,
            besides_member=fact.holder_member_id,
            branches=branches,
            facts={
                "claim": str(fact.claim_id),
                "holder": str(fact.holder_member_id),
                "project": str(fact.project_id),
                "scope": fact.scope,
            },
            ref=encode("clm", fact.claim_id),
        )


def lock_released_text(item: str | None) -> str:
    """What the holder's sessions hear when another member released their work item lock: baton's words, the item's
    id cleaned into its slot; a lock whose item has no readable id names none."""
    what = sanitize_inline(item) if item else "a work item"
    return f"baton: another member released your lock on {what}; check who works on it now before you go on"


@service
class LockReleaseNotices:
    """R54.7 and R24.4: when another member releases a member's work item lock (a delegation, or closing the item),
    each live session of the holder hears it once, at its next answer, as a lost claim naming the item. The lock is
    the member's, held by no session, so every live session of theirs hears it; the holder's own release tells none.
    """

    def __init__(
        self, sessions: SessionRepository, notices: NoticeQueue, items: ItemDirectory, clock: DatabaseClock
    ) -> None:
        self._sessions = sessions
        self._notices = notices
        self._items = items
        self._clock = clock

    @app_event_listener
    async def on_item_lock_changed(self, fact: ItemLockChanged) -> None:
        holder = fact.holder_member_id
        by = fact.attribution.member_id if fact.attribution is not None else None
        if fact.cause != "released" or holder is None or by == holder:
            return
        sessions = await self._sessions.live_of_member(fact.org_id, holder)
        if not sessions:
            return
        names = await self._items.human_ids(fact.org_id, [fact.item_id])
        text = lock_released_text(names.get(fact.item_id))
        now = await self._clock.now()
        for session_id in sessions:
            await self._notices.add(
                Notice(fact.org_id, uuid7(), session_id, "claim_lost", text, now, encode("clm", fact.claim_id))
            )
