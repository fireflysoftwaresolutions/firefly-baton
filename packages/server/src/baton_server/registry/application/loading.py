"""Loading this release's built-in documents and item types into every organization when the server starts
(data-model.md, "Schema registry and item types").

The documents are read and checked once by ``BuiltInCatalog`` (a problem refuses the start, D108); once the
application is ready, each organization gets the references and types it is missing, in a system unit of its own,
journaled as ``schema.published`` and ``item_type.created`` by the system. An existing reference is never updated:
a release that changes a built-in document ships it as a new version. The loader is a bean only where the
registry's repository is.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from pyfly.container import component
from pyfly.context import ApplicationReadyEvent, app_event_listener, conditional_on_bean
from pyfly.data import Isolation, transactional

from baton_server.registry.application.ports import SchemaDocumentRepository
from baton_server.registry.application.services import RegistryService
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

LOAD_REQUEST_ID = "registry-load"


@component
@conditional_on_bean(SchemaDocumentRepository)
class BuiltInLoader:
    def __init__(self, registry: RegistryService) -> None:
        self._registry = registry

    @app_event_listener
    async def on_ready(self, _: ApplicationReadyEvent) -> None:
        await self.load_everywhere()

    async def load_everywhere(self) -> dict[uuid.UUID, tuple[int, int]]:
        """Every organization's missing documents and types; answers what each organization received."""
        with bind_transaction_settings(TransactionSettings.resolver(LOAD_REQUEST_ID)):
            organizations = await self._organizations()
        loaded: dict[uuid.UUID, tuple[int, int]] = {}
        for org_id in organizations:
            with bind_transaction_settings(TransactionSettings.system(org_id, LOAD_REQUEST_ID)):
                loaded[org_id] = await self._load(org_id)
        return loaded

    @transactional(read_only=True)
    async def _organizations(self) -> Sequence[uuid.UUID]:
        return await self._registry.organizations()

    @retry_transient
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def _load(self, org_id: uuid.UUID) -> tuple[int, int]:
        return await self._registry.seed(org_id)
