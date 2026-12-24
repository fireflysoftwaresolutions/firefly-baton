"""The portfolio's commands and queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first, ids already decoded from their TypeIDs; each answers the contract's body
(``bodies.py``), or nothing for an operation that answers 204.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.portfolio.domain.values import UNSET, Unset
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


# -- projects --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CreateProject(Command[Body]):
    principal: Principal
    registration: ProjectRegistration


@dataclass(frozen=True)
class UpdateProject(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    changes: ProjectChanges
    based_on: int | None
    reason: str | None = None
    work_to: uuid.UUID | None = None
    """With a change of team, who takes the open work of the people who leave (R58.3)."""


@dataclass(frozen=True)
class ArchiveProject(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    archived: bool = True
    reason: str | None = None


@dataclass(frozen=True)
class BindSource(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    url: str
    kind: str
    path_prefix: str = ""
    provider: str | None = None
    name: str | None = None
    base_uri: str | None = None


@dataclass(frozen=True)
class UnbindSource(Command[None]):
    principal: Principal
    project_id: uuid.UUID
    binding_id: uuid.UUID


@dataclass(frozen=True)
class PutProjectGrant(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    member_id: uuid.UUID
    role: str
    reason: str
    work_to: uuid.UUID | None = None


@dataclass(frozen=True)
class DeleteProjectGrant(Command[None]):
    principal: Principal
    project_id: uuid.UUID
    member_id: uuid.UUID


@dataclass(frozen=True)
class RevokeProjectGrant(Command[None]):
    """``revokeProjectGrant``: the grant goes (or stays as viewer) and the member's open work moves to ``work_to``."""

    principal: Principal
    project_id: uuid.UUID
    member_id: uuid.UUID
    reason: str
    work_to: uuid.UUID | None = None
    keep_viewer: bool = False


@dataclass(frozen=True)
class UpdateNoteSection(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    section: str
    text: str
    reason: str
    based_on: int | None
    title: str | None = None


@dataclass(frozen=True)
class UpdateInitiativeSection(Command[Body]):
    principal: Principal
    initiative_id: uuid.UUID
    section: str
    text: str
    reason: str
    based_on: int | None
    title: str | None = None


@dataclass(frozen=True)
class PutProjectPolicy(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    document: Mapping[str, Any]
    reason: str
    based_on: int | None


@dataclass(frozen=True)
class PutPolicyDefaults(Command[Body]):
    principal: Principal
    document: Mapping[str, Any]
    reason: str
    based_on: int | None


@dataclass(frozen=True)
class PutDeliveryPolicy(Command[Body]):
    """A project's (``project_id``) or an initiative's (``initiative_id``) delivery policy."""

    principal: Principal
    document: Mapping[str, Any]
    reason: str
    based_on: int | None
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ReportOperation(Command[None]):
    principal: Principal
    kind: str
    target: str | None = None
    project_id: uuid.UUID | None = None
    at: dt.datetime | None = None


@dataclass(frozen=True)
class ListProjects(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    status: str | None = None
    team_id: uuid.UUID | None = None
    tag: str | None = None
    text: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetProject(Query[Body]):
    principal: Principal
    project_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class PreviewProjectMove(Query[Body]):
    """``previewProjectMove``: who loses their role if the project moves to ``team_id``, and their open work."""

    principal: Principal
    project_id: uuid.UUID
    team_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class PreviewProjectGrantRevoke(Query[Body]):
    """``previewProjectGrantRevoke``: the member's open work that moves if their grant is revoked."""

    principal: Principal
    project_id: uuid.UUID
    member_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class ResolveProject(Query[Body]):
    principal: Principal
    key: str | None = None
    remote: str | None = None
    path: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListBindings(Query[list[Body]]):
    principal: Principal
    project_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListProjectGrants(Query[list[Body]]):
    principal: Principal
    project_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetNote(Query[Body]):
    principal: Principal
    project_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetProjectPolicy(Query[Body]):
    principal: Principal
    project_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListPolicyVersions(Query[Body]):
    principal: Principal
    project_id: uuid.UUID
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetPolicyDefaults(Query[Body]):
    principal: Principal
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetDeliveryPolicy(Query[Body]):
    principal: Principal
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


# -- initiatives -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CreateInitiative(Command[Body]):
    principal: Principal
    slug: str
    name: str
    project_ids: tuple[uuid.UUID, ...]
    goal: str | None = None
    scope_in: str | None = None
    scope_out: str | None = None


@dataclass(frozen=True)
class UpdateInitiative(Command[Body]):
    principal: Principal
    initiative_id: uuid.UUID
    reason: str
    based_on: int | None
    name: str | Unset = UNSET
    status: str | Unset = UNSET
    goal: str | Unset = UNSET
    scope_in: str | Unset = UNSET
    scope_out: str | Unset = UNSET
    current_state: str | Unset = UNSET


@dataclass(frozen=True)
class JoinInitiative(Command[Body]):
    principal: Principal
    initiative_id: uuid.UUID
    project_id: uuid.UUID
    reason: str


@dataclass(frozen=True)
class LeaveInitiative(Command[None]):
    principal: Principal
    initiative_id: uuid.UUID
    project_id: uuid.UUID


@dataclass(frozen=True)
class PutWorkstream(Command[Body]):
    principal: Principal
    initiative_id: uuid.UUID
    project_id: uuid.UUID
    state: str
    based_on: int | None
    owner_member_id: uuid.UUID | None = None
    next_step: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class WriteInitiativeContract(Command[Body]):
    """``createInitiativeContract`` without ``contract_id``, ``updateInitiativeContract`` with it."""

    principal: Principal
    initiative_id: uuid.UUID
    kind: str
    name: str
    version_label: str
    owner_project_id: uuid.UUID
    description: str | None = None
    contract_id: uuid.UUID | None = None
    based_on: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class WriteRisk(Command[Body]):
    """``createRisk`` without ``risk_id``, ``updateRisk`` with it."""

    principal: Principal
    initiative_id: uuid.UUID
    title: str
    likelihood: str
    impact: str
    status: str | None = None
    mitigation: str | None = None
    risk_id: uuid.UUID | None = None
    based_on: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ListInitiatives(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    status: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetInitiative(Query[Body]):
    principal: Principal
    initiative_id: uuid.UUID
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


# -- research corpora and document aliases (R42.4, ADR 0031) -------------------------------------------------------


@dataclass(frozen=True)
class ListCorpusEntries(Query[Body]):
    principal: Principal
    source_id: uuid.UUID
    version: int | None = None
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class AddCorpusEntry(Command[Body]):
    principal: Principal
    source_id: uuid.UUID
    title: str
    retrieved_at: dt.datetime
    uri: str | None = None
    result_id: uuid.UUID | None = None


@dataclass(frozen=True)
class RemoveCorpusEntry(Command[None]):
    principal: Principal
    source_id: uuid.UUID
    entry_id: uuid.UUID


@dataclass(frozen=True)
class ListDocumentAliases(Query[Body]):
    principal: Principal
    source_id: uuid.UUID
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ReportDocumentAlias(Command[Body]):
    principal: Principal
    source_id: uuid.UUID
    uri: str
    provider_id: str


@dataclass(frozen=True)
class ListMilestones(Query[Body]):
    principal: Principal
    project_id: uuid.UUID
    state: str | None = None
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class GetMilestone(Query[Body]):
    principal: Principal
    milestone_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class CreateMilestone(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    name: str
    due_date: dt.date | None = None
    description: str | None = None


@dataclass(frozen=True)
class UpdateMilestone(Command[Body]):
    principal: Principal
    milestone_id: uuid.UUID
    name: str | None = None
    due_date: dt.date | None = None
    clear_due_date: bool = False
    description: str | None = None
    clear_description: bool = False
    based_on: int | None = None


@dataclass(frozen=True)
class TransitionMilestone(Command[Body]):
    principal: Principal
    milestone_id: uuid.UUID
    event: str
    reason: str | None = None
    based_on: int | None = None
