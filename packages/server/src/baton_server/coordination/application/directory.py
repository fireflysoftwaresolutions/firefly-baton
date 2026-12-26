"""What coordination reads of other contexts, through their published APIs only (overview, "Context map").

``PortfolioProjects`` answers the ``Projects`` port from ``portfolio.application.api`` (the project of a path, its
effective policy as coordination's values, the caller's project role), and ``WorkItems`` the ``Items`` port from
``work.application.api`` (work items by their human ids).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import service

from baton_server.coordination.application.ports import DocumentHome, Items, PathProject, Projects, SourceInfo
from baton_server.coordination.domain.claims import Mode
from baton_server.coordination.domain.policy import DEFAULT_CONNECTOR_LEASE, CoordinationPolicy, Enforcement
from baton_server.portfolio.application.api import PortfolioApi, SourceBinding, SourceRef
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.work.application.api import ItemDirectory


def policy_from(values: Mapping[str, Any], version: int = 1) -> CoordinationPolicy:
    """Coordination's part of an effective policy document (R8.1; claims.md "Limits"); absent values keep their
    defaults."""
    defaults = CoordinationPolicy()
    return CoordinationPolicy(
        lease_time=dt.timedelta(minutes=int(values.get("lease_minutes", 10))),
        max_hold=dt.timedelta(minutes=int(values.get("max_hold_minutes", 480))),
        lock_time=dt.timedelta(hours=int(values.get("lock_hours", 8))),
        connector_claim_lease=dt.timedelta(
            minutes=int(values.get("connector_claim_lease_minutes", DEFAULT_CONNECTOR_LEASE.total_seconds() // 60))
        ),
        enforcement=Enforcement(values.get("enforcement", defaults.enforcement.value)),
        case_sensitive=values.get("path_case", "insensitive") == "sensitive",
        exempt_paths=tuple(values.get("exempt_paths", defaults.exempt_paths)),
        shared_paths=tuple(values.get("shared_paths", defaults.shared_paths)),
        auto_mode=Mode(values.get("auto_mode", defaults.auto_mode.value)),
        auto_claim=bool(values.get("auto_claim", defaults.auto_claim)),
        fail_closed=values.get("fail", "open") == "closed",
        kinds_needing_claims=tuple(values.get("kinds_needing_claims", defaults.kinds_needing_claims)),
        policy_version=version,
    )


def _source_info(ref: SourceRef) -> SourceInfo:
    return SourceInfo(ref.id, ref.kind, ref.project_ids, ref.name)


@service
class PortfolioProjects(Projects):
    def __init__(self, portfolio: PortfolioApi) -> None:
        self._portfolio = portfolio

    async def _policy(self, org_id: uuid.UUID, project_id: uuid.UUID) -> CoordinationPolicy:
        effective = await self._portfolio.effective_policy(org_id, project_id)
        return policy_from(effective.values, effective.project_version or effective.defaults_version)

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        binding = await self._portfolio.project_of_path(org_id, source_id, path)
        if binding is None:
            return None
        policy = await self._policy(org_id, binding.project_id)
        return PathProject(binding.project_id, policy, binding.archived, binding.source_kind, binding.base_uri)

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        return await self._path_projects(org_id, await self._portfolio.projects_of_paths(org_id, source_id, paths))

    async def projects_and_roles_of_paths(
        self, principal: Principal, source_id: uuid.UUID, paths: Sequence[str]
    ) -> tuple[Mapping[str, PathProject], Mapping[uuid.UUID, ProjectRole]]:
        bindings, roles = await self._portfolio.projects_of_paths_with_roles(principal, source_id, paths)
        return await self._path_projects(principal.org_id, bindings), roles

    async def _path_projects(
        self, org_id: uuid.UUID, bindings: Mapping[str, SourceBinding]
    ) -> Mapping[str, PathProject]:
        policies = {
            project_id: await self._policy(org_id, project_id)
            for project_id in dict.fromkeys(binding.project_id for binding in bindings.values())
        }
        return {
            path: PathProject(
                binding.project_id,
                policies[binding.project_id],
                binding.archived,
                binding.source_kind,
                binding.base_uri,
                source=_source_info(binding.source) if binding.source is not None else None,
            )
            for path, binding in bindings.items()
        }

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        found = (await self._portfolio.projects(org_id, [project_id])).get(project_id)
        if found is None:
            return None
        return PathProject(project_id, await self._policy(org_id, project_id), found.archived, name=found.name)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return (await self._portfolio.roles(principal)).get(project_id)

    async def project_roles(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectRole]:
        roles = await self._portfolio.roles(principal)
        return {project_id: roles[project_id] for project_id in project_ids if project_id in roles}

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return frozenset(await self._portfolio.roles(principal))

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return await self._portfolio.single_source(org_id, project_id)

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        found = await self._portfolio.document_identity(org_id, project_id, uri=uri, provider_id=provider_id)
        if found is None:
            return None
        return DocumentHome(found.source_id, found.path_case, found.uri_key, found.provider_id)

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None:
        found = (await self._portfolio.source_refs(org_id, [source_id])).get(source_id)
        return _source_info(found) if found is not None else None

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        return await self._portfolio.dataset_source(org_id, project_id, namespace, name)

    async def default_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return await self._portfolio.single_source(org_id, project_id)


@service
class WorkItems(Items):
    def __init__(self, directory: ItemDirectory) -> None:
        self._directory = directory

    async def human_ids(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        if not item_ids:
            return {}
        found = await self._directory.item_summaries(org_id, item_ids)
        return {item_id: summary.human_id for item_id, summary in found.items()}

    async def ids(self, org_id: uuid.UUID, human_ids: Sequence[str]) -> Mapping[str, uuid.UUID]:
        if not human_ids:
            return {}
        found = await self._directory.items_by_human_id(org_id, human_ids)
        return {human_id: summary.id for human_id, summary in found.items()}
