"""A record never references a text that is not stored: every write of a ``*_text_id`` column goes through
``shared.persistence.records``, which refuses an unstored ``TextField`` (and a missing required one) with
``UnstoredTextError`` naming the table and column, instead of writing NULL and losing the text on every read.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.records import UnstoredTextError, required_text_id, text_id
from packages.server.tests.integration.units import in_unit, slice_of

ADAPTERS = Path(__file__).parents[2] / "src" / "baton_server"
UNSTORED = TextField("reason", "not stored yet", None)


@pytest.mark.parametrize("helper", [text_id, required_text_id], ids=["optional", "required"])
def test_a_text_that_is_not_stored_is_refused_naming_its_table_and_column(
    helper: Callable[[TextField, str], uuid.UUID | None],
) -> None:
    with pytest.raises(UnstoredTextError, match=r"^claims\.reason_text_id: the text is not stored") as refused:
        helper(UNSTORED, "claims.reason_text_id")
    assert refused.value.column == "claims.reason_text_id"


def test_a_required_text_left_out_is_refused_naming_its_table_and_column() -> None:
    with pytest.raises(UnstoredTextError, match=r"^runs\.goal_text_id: the text is required"):
        required_text_id(None, "runs.goal_text_id")
    assert text_id(None, "claims.reason_text_id") is None  # an optional text may be absent


def test_no_adapter_takes_a_texts_id_without_the_check() -> None:
    """``<record>.<field>.text_id`` read outside ``records.py`` is the unchecked path that wrote silent NULLs."""
    unchecked = re.compile(r"\b[a-z_]+\.[a-z_]+\.text_id\b")
    found = [
        f"{path.relative_to(ADAPTERS)}:{number}: {line.strip()}"
        for path in sorted(ADAPTERS.glob("*/adapters/persistence/*.py"))
        + sorted(ADAPTERS.glob("shared/persistence/*.py"))
        if path.name != "records.py"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if unchecked.search(line) and not line.lstrip().startswith("#")
    ]
    assert found == []


@pytest.fixture
async def coordination(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, ClaimRepository, pool_size=2) as context:
        yield context


async def test_a_claim_written_with_an_unstored_reason_is_refused_and_nothing_is_written(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id, claim_id = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            organization.id,
            session_id,
            organization.agent_id,
            organization.member_id,
        )
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, lease_class, holder_session_id, "
            "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, hold_until) "
            "VALUES ($1, $2, 'named', 'named:deploy', "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:deploy', 0), 'session', $3, $4, "
            "'exclusive', 'granted', 'lock:deploy', 'cli', nextval('baton.fencing_token_seq'), now(), "
            "now() + interval '8 hours')",
            organization.id,
            claim_id,
            session_id,
            organization.member_id,
        )
    claims = ClaimRepository()

    async def release_with_an_unstored_reason() -> None:
        scope = (await claims.open(organization.id, ["named:deploy"]))["named:deploy"]
        [claim] = await scope.candidates()
        claim.reason = UNSTORED
        await scope.update(claim)

    settings = TransactionSettings(organization.id, organization.member_id, "text-references")
    with pytest.raises(UnstoredTextError, match=r"^claims\.reason_text_id"):
        await in_unit(settings, release_with_an_unstored_reason, retried=False)
    async with baton.connect() as observer:
        version = await observer.fetchval("SELECT version FROM baton.claims WHERE id = $1", claim_id)
    assert version == 1  # the refused write never reached the row
