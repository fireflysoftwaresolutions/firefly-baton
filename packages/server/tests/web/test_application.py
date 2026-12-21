"""The composed application: component scanning of ``baton_server`` finds the platform's beans, and the ASGI app is
pyfly's (no database is needed to build it; the context starts with the server's lifespan)."""

import pytest
from pyfly.core import PyFlyApplication

from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.commands import BootstrapOrganizationHandler
from baton_server.shared.web.commands import CommandGateway
from baton_server.shared.web.principal import BatonPermissionEvaluator
from baton_server.shared.web.problems import ProblemAdvice
from baton_server.shared.web.security import (
    BatonAuthenticationFilter,
    ConsoleCsrfFilter,
    RateLimitFilter,
    ResponsePolicyFilter,
)

PLATFORM = (
    ProblemAdvice,
    BatonPermissionEvaluator,
    ResponsePolicyFilter,
    ConsoleCsrfFilter,
    BatonAuthenticationFilter,
    RateLimitFilter,
    CommandGateway,
    Authenticator,
    BootstrapOrganizationHandler,
)


@pytest.fixture
def application(monkeypatch: pytest.MonkeyPatch) -> PyFlyApplication:
    monkeypatch.setenv("PYFLY_PROFILES_ACTIVE", "test")
    return PyFlyApplication(BatonApplication, config_path=configuration_path())


def test_the_scan_registers_every_platform_bean(application: PyFlyApplication) -> None:
    registered = set(application.context.container._registrations)
    assert [bean.__name__ for bean in PLATFORM if bean not in registered] == []


def test_the_test_profile_is_active_and_pyflys_problem_mode_and_csrf_filter_are_off(
    application: PyFlyApplication,
) -> None:
    assert application.context.environment.active_profiles == ["test"]
    assert application.config.get("pyfly.web.problem-details.enabled") in (False, "false")
    assert application.config.get("pyfly.security.csrf.enabled") in (False, "false")


def test_the_served_app_is_pyflys_and_serves_no_generated_document(application: PyFlyApplication) -> None:
    app = create_application(application)
    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/openapi.json" not in paths
    assert "/docs" not in paths


async def test_facts_between_contexts_go_through_pyflys_event_publisher() -> None:
    from pyfly.context import ApplicationEventPublisher
    from pyfly.core import Config
    from pyfly.testing.slice_context import slice_context

    from baton_server.app import CompositionRoot
    from baton_server.shared.kernel.facts import FactPublisher

    async with await slice_context(CompositionRoot, config=Config({"pyfly": {"data": {"enabled": False}}})) as context:
        assert isinstance(context.get_bean(FactPublisher), ApplicationEventPublisher)
