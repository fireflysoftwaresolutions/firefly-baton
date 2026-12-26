"""State verification's refusals and settings that need no database: a project the verifier cannot show the caller
sees (no project directory to ask) is refused, and the idle timeout a waiting unit takes during the walk is the
runtime role's transaction timeout in deploy/postgres/install.sql."""

import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_server.journal.adapters.persistence.state import IDLE_DURING_WALK
from baton_server.journal.application.state_verification import StateVerifier
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface

INSTALLATION = Path(__file__).resolve().parents[5] / "deploy" / "postgres" / "install.sql"
ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000a1")
IDA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a1da")


def auditor() -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=IDA,
        org_role=OrgRole.AUDITOR,
    )


def without_directory() -> StateVerifier:
    """A verifier pyfly built with no ``Readers`` bean: the optional port injected as None."""
    unused: Any = None
    return StateVerifier(unused, unused, unused, unused, readers=None)


async def test_a_named_project_is_refused_when_no_project_directory_can_tell_whether_the_caller_sees_it() -> None:
    with pytest.raises(NotFound):
        await without_directory().require_project(auditor(), uuid.uuid4())


async def test_a_walk_over_every_project_needs_no_project_directory() -> None:
    await without_directory().require_project(auditor(), None)  # nothing to refuse: no project is named


def test_a_unit_waiting_for_a_walk_idles_as_long_as_the_runtime_roles_transaction_timeout() -> None:
    installed = re.search(
        r"ALTER ROLE baton_app SET transaction_timeout = '([^']+)';", INSTALLATION.read_text(encoding="utf-8")
    )

    assert installed is not None, "install.sql sets baton_app's transaction_timeout"
    assert installed.group(1) == IDLE_DURING_WALK
