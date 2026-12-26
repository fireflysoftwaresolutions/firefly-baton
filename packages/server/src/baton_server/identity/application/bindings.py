"""Identity's ports bound to the contexts that answer them.

The portfolio, the inbox, execution and the ledger depend on identity themselves, so their APIs are looked up when
first used (``Provider``), never while the container builds identity.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence

from pyfly.container import Provider, component

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.ports import (
    AccessRestored,
    MemberNotices,
    OpenNotices,
    ProjectDirectory,
    RecordNames,
    RestoredGrants,
    TeamHandover,
    TeamProject,
)
from baton_server.identity.domain.confirmations import Name, host_name
from baton_server.inbox.application.api import InboxApi, InboxKind
from baton_server.ledger.application.api import LedgerApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import Principal, ProjectRole


@component
class PortfolioProjectDirectory(ProjectDirectory):
    def __init__(self, portfolio: Provider[PortfolioApi]) -> None:
        self._portfolio = portfolio

    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[TeamProject]:
        found = await self._portfolio.get().team_projects(org_id, team_id)
        return [TeamProject(project.id, project.key, project.archived) for project in found]

    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        return await self._portfolio.get().projects_of_members(org_id, member_ids)


@component
class ContextRecordNames(RecordNames):
    """The names of the portfolio's, execution's and the ledger's records a person confirmation's summary names,
    each by the rule the record's own reads follow: projects the caller may see; milestones and initiatives of
    such projects; runs, steps, sessions and lanes the caller may see (``describe``, ``step_names``,
    ``session_hosts``, ``lane_labels``); results and checks of such projects."""

    kinds = frozenset({"prj", "mst", "ini", "run", "stp", "ses", "lan", "res", "chk"})

    def __init__(
        self, portfolio: Provider[PortfolioApi], execution: Provider[ExecutionApi], ledger: Provider[LedgerApi]
    ) -> None:
        self._portfolio = portfolio
        self._execution = execution
        self._ledger = ledger

    async def names(self, principal: Principal, kind: str, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Name]:
        portfolio, org_id = self._portfolio.get(), principal.org_id
        match kind:
            case "prj":
                visible = await portfolio.visible_projects(principal)
                found = await portfolio.projects(org_id, [project for project in ids if project in visible])
                return {project.id: Name(project.name) for project in found.values()}
            case "mst":
                return {
                    milestone: Name(name)
                    for milestone, name in (await portfolio.milestone_names(principal, ids)).items()
                }
            case "ini":
                readable = await portfolio.initiatives(principal)
                found = await portfolio.initiative_summaries(org_id, [i for i in ids if i in readable])
                return {initiative.id: Name(initiative.name) for initiative in found.values()}
            case "run":
                views = await self._execution.get().describe(principal, "run", ids)
                return {run: Name(view.label) for run, view in views.items()}
            case "stp":
                # A step's number is baton's and stands bare; its name is its author's: "step 3 «1. collect»".
                found = await self._execution.get().step_names(principal, ids)
                return {step: Name(name, f"step {number} ") for step, (number, name) in found.items()}
            case "ses":
                # A session reads as the program it runs in: "claude-code session", "mcp:«reporting-desk» session".
                hosts = await self._execution.get().session_hosts(principal, ids)
                return {session: host_name(host, " session") for session, host in hosts.items()}
            case "lan":
                return {
                    lane: Name(label)
                    for lane, label in (await self._execution.get().lane_labels(principal, ids)).items()
                }
            case "res" | "chk":
                return await self._ledger_names(principal, kind, ids)
            case _:
                return {}

    async def _ledger_names(self, principal: Principal, kind: str, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Name]:
        ledger = self._ledger.get()
        if kind == "chk":
            found = await ledger.check_names(principal.org_id, ids)
        else:
            found = {
                result: named
                for result in ids
                if (named := await ledger.result_name(principal.org_id, result)) is not None
            }
        visible = await self._portfolio.get().visible_projects(principal)
        return {
            record: Name(chosen, words)
            for record, (words, chosen, project) in found.items()
            if project is not None and project in visible
        }


@component
class PortfolioTeamHandover(TeamHandover):
    def __init__(self, portfolio: Provider[PortfolioApi]) -> None:
        self._portfolio = portfolio

    async def projects_kept_by_grant(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().projects_kept_by_grant(org_id, member_id, project_ids)

    async def work_to_hand_over(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> Mapping[str, object]:
        return await self._portfolio.get().work_to_hand_over(org_id, member_ids, project_ids)


@component
class PortfolioRestoredGrants(RestoredGrants):
    def __init__(self, portfolio: Provider[PortfolioApi]) -> None:
        self._portfolio = portfolio

    async def lower_after_restore(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        role: ProjectRole | None,
        receiver_id: uuid.UUID | None,
    ) -> AccessRestored:
        done = await self._portfolio.get().lower_grant_after_restore(org_id, project_id, member_id, role, receiver_id)
        return AccessRestored(done.value)

    async def works_in(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().works_in(org_id, member_id)


@component
class InboxMemberNotices(MemberNotices):
    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None:
        if member_ids:
            await self._inbox.get().notify(
                org_id,
                member_ids=member_ids,
                kind=InboxKind.NOTICE.value,
                ref_type=ref_type,
                ref_id=ref_id,
                summary=summary,
                project_id=None,
            )


@component
class InboxOpenNotices(OpenNotices):
    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def holders(self, org_id: uuid.UUID, *, summary: str, ref_type: str, ref_id: str) -> frozenset[uuid.UUID]:
        return await self._inbox.get().open_notice_holders(org_id, ref_type=ref_type, ref_id=ref_id, summary=summary)
