"""Which claims a handoff may carry (R35.11, D699), through the whole served application on PostgreSQL 17: Ana's
coding session holds ``src/a.py``, Ben's holds ``src/b.py``, and Ana's pending handoff to Cara carries ``src/a.py``.
Ana's proposals to Raj carrying Ben's claim, or her own carried one, are refused; nothing is proposed, carried or
journaled, and the handoff to Cara stays as it was.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import MODERN, connected, path_claim, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

CONTEXT = {"current_state": "The fee tables are half done.", "next_steps": "Finish the tables."}


async def coding_session(served: Running, token: str, org: Organization) -> str:
    """A Claude Code session in the organization's repository, started by the server's own session service."""
    principal = await served.bean(Authenticator).authenticate_bearer(token, "req-carry-refusals")
    request = SessionStartRequest(
        host_kind="claude-code",
        host_session_id=uuid.uuid4().hex,
        branch="main",
        remote=f"github.com/{org.slug}/repo",
    )
    sessions = served.bean(SessionService)
    begun = await served.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return encode("ses", begun.session.id)


async def call(served: Running, token: str, tool: str, arguments: dict[str, Any]) -> Any:
    async with connected(served.url, token, MODERN) as client:
        return await client.call_tool(tool, arguments)


async def hold(served: Running, token: str, session: str, org: Organization, path: str) -> dict[str, Any]:
    held = await call(served, token, "baton_claim", {**path_claim(org, path), "session": session})
    assert not held.is_error, text_of(held)
    return dict((held.structured_content or {})["claim"])


def handoff(session: str, receiver: uuid.UUID, *claims: tuple[str, int]) -> dict[str, Any]:
    return {
        "session": session,
        "receiver": {"kind": "member", "member": encode("mbr", receiver)},
        "claims": [{"claim": claim, "fencing_token": token} for claim, token in claims],
        "context": CONTEXT,
    }


async def stored(baton: Any, org: Organization) -> tuple[list[Any], list[Any], int]:
    """The organization's handoffs, which handoff carries each claim, and how many journal entries there are."""
    async with baton.transaction("baton_app", org.id) as connection:
        handoffs = await connection.fetch(
            "SELECT id, state, receiver_member_id, expires_at, version FROM handoffs WHERE org_id = $1 ORDER BY id",
            org.id,
        )
        claims = await connection.fetch(
            "SELECT id, state, carried_by_handoff_id, fencing_token FROM claims WHERE org_id = $1 ORDER BY id", org.id
        )
        entries = await connection.fetchval("SELECT count(*) FROM journal_entries WHERE org_id = $1", org.id)
    return [tuple(row) for row in handoffs], [tuple(row) for row in claims], int(entries)


async def test_a_handoff_carrying_anothers_claim_or_one_already_carried_is_refused_and_the_pending_one_is_kept(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-506: Ana holds `src/a.py`, Ben holds `src/b.py`, and Ana's pending handoff to Cara carries `src/a.py`; Ana
    proposes to Raj a handoff carrying `src/b.py`, and another carrying `src/a.py`. Both are refused, and the handoff
    to Cara is unchanged. As the contract says (D699), Ben's claim is unknown to Ana: it answers 404 exactly as an id
    that names no claim does, so no refusal tells her that another session's claim exists; her carried claim answers
    409 `carried-elsewhere`, carried by another pending handoff."""
    ana = await issue(organization)
    ana_session = await coding_session(application, ana, organization)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    ben_session = await coding_session(application, ben, organization)
    cara = (await add_member(baton, organization, "Cara")).member_id
    raj = (await add_member(baton, organization, "Raj")).member_id
    anas = await hold(application, ana, ana_session, organization, "src/a.py")
    bens = await hold(application, ben, ben_session, organization, "src/b.py")
    to_cara = await call(
        application, ana, "baton_handoff", handoff(ana_session, cara, (anas["id"], anas["fencing_token"]))
    )
    assert not to_cara.is_error, text_of(to_cara)
    pending = decode((to_cara.structured_content or {})["id"], "hof")
    before = await stored(baton, organization)

    of_ben = await call(
        application, ana, "baton_handoff", handoff(ana_session, raj, (bens["id"], bens["fencing_token"]))
    )
    unknown = await call(application, ana, "baton_handoff", handoff(ana_session, raj, (encode("clm", uuid.uuid4()), 1)))
    carried = await call(
        application, ana, "baton_handoff", handoff(ana_session, raj, (anas["id"], anas["fencing_token"]))
    )

    refused = problem(of_ben)
    assert (refused["status"], refused["slug"]) == (404, "not-found")
    assert {key: refused[key] for key in ("status", "slug", "title", "detail")} == {
        key: problem(unknown)[key] for key in ("status", "slug", "title", "detail")
    }
    assert "Ben" not in text_of(of_ben)
    assert bens["id"] not in text_of(of_ben)
    assert (problem(carried)["status"], problem(carried)["slug"]) == (409, "carried-elsewhere")
    assert "another pending handoff" in problem(carried)["detail"]
    after = await stored(baton, organization)
    assert after == before
    handoffs, claims, _ = after
    assert [(row[0], row[1], row[2]) for row in handoffs] == [(pending, "proposed", cara)]
    carriers = {row[0]: row[2] for row in claims}
    assert carriers[decode(anas["id"], "clm")] == pending
    assert carriers[decode(bens["id"], "clm")] is None
