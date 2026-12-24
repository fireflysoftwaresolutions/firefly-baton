"""The server's own context gives the once-a-day sign-in notices their marks in PostgreSQL (revision 0053, D460).

``ProviderSignIn`` and the hourly job take the notice marks as an optional bean, so a slice without it still starts;
without the bean, the sign-in keeps its marks in the process's rate limiter and the hourly job forgets none, and
every replica would tell the admins again. Started as a deployment starts it (the test profile, the runtime role,
the scheduler off), both hold ``SqlSignInNoticeMarks``, the same one.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pyfly.core import PyFlyApplication

from baton_server.app import BatonApplication, configuration_path
from baton_server.identity.adapters.persistence.sign_in_notices import SqlSignInNoticeMarks
from baton_server.identity.application.org_sign_in import ProviderSignIn
from baton_server.identity.application.sign_in_jobs import SignInHourly
from baton_server.identity.application.sign_in_settings import SignInSettingsService
from packages.server.tests.integration.test_job_locks import environment, server_environment


@pytest.fixture(scope="module")
def database(database_factory: Callable[..., Any]) -> Any:
    return database_factory("baton_app_beans")


async def test_the_sign_in_and_its_hourly_job_hold_the_notice_marks_in_postgresql(database: Any) -> None:
    with environment(server_environment(database)):
        application = PyFlyApplication(BatonApplication, config_path=configuration_path())
        await application.startup()
    try:
        signs = application.context.get_bean(ProviderSignIn)
        hourly = application.context.get_bean(SignInHourly)
    finally:
        await application.shutdown()

    assert isinstance(signs._notice_marks, SqlSignInNoticeMarks)
    assert hourly._notice_marks is signs._notice_marks
    assert isinstance(hourly._tests, SignInSettingsService), "the hourly job expires the provider tests"
