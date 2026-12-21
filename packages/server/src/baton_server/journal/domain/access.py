"""Who may read which part of the journal (contracts/openapi.yaml ``x-baton-authorization``, D51, ADR 0025, C-BE-28).

- **Entries.** An admin or auditor reads the whole organization. Anyone else reads the entries of the projects they
  may see and the entries attributed to themselves; organization and initiative entries of other people stay out.
- **Chains.** Heads, checkpoints and verification name sequence numbers, hashes and times only, so every journal
  reader sees the organization chain and the chains of the projects they may see; initiative chains are open to
  admins and auditors.
- **Exports** carry every entry of a chain: the organization and initiative chains only to admins and auditors, a
  project chain to the project's readers. Texts travel in an export only for an admin or auditor (C-BE-28).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from pyfly.domain import ValueObject

from baton_server.shared.kernel.events import ChainKind, ChainRef
from baton_server.shared.kernel.principal import OrgRole

WHOLE_ORGANIZATION_ROLES = frozenset({OrgRole.ADMIN, OrgRole.AUDITOR})

HISTORY_FILTERS = ("member", "agent", "device", "session")
"""The ``listJournalEntries`` filters that can name another member's history (D51)."""


@dataclass(frozen=True, slots=True)
class Reader(ValueObject):
    """A journal reader: their member, whether they read the whole organization, and the projects they may see."""

    member_id: uuid.UUID | None
    whole_organization: bool
    projects: frozenset[uuid.UUID]

    @classmethod
    def of(cls, member_id: uuid.UUID | None, role: OrgRole | None, projects: frozenset[uuid.UUID]) -> Reader:
        return cls(member_id, role in WHOLE_ORGANIZATION_ROLES, projects)

    def sees_entry(self, *, project_id: uuid.UUID | None, member_id: uuid.UUID | None) -> bool:
        if self.whole_organization:
            return True
        if self.member_id is not None and member_id == self.member_id:
            return True
        return project_id is not None and project_id in self.projects

    def sees_chain(self, chain: ChainRef) -> bool:
        if self.whole_organization or chain.kind is ChainKind.ORGANIZATION:
            return True
        return chain.kind is ChainKind.PROJECT and chain.owner_id in self.projects

    def exports_chain(self, chain: ChainRef) -> bool:
        if self.whole_organization:
            return True
        return chain.kind is ChainKind.PROJECT and chain.owner_id in self.projects

    @property
    def reads_texts(self) -> bool:
        """Texts in an export (with ``journal:export``, which the operation itself requires)."""
        return self.whole_organization
