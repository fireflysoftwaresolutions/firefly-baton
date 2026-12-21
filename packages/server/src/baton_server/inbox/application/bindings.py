"""The inbox's ports bound to the contexts that answer them: identity answers ``Directory`` as it is."""

from __future__ import annotations

from pyfly.container import bean, configuration

from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.ports import Directory


@configuration
class InboxBindings:
    @bean
    def inbox_directory(self, identity: IdentityApi) -> Directory:
        return identity
