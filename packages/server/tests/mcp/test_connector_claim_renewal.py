"""A chat's tool calls keep its claims (ADR 0040, R38.24), through the whole server on PostgreSQL 17: a call of a
connector session renews each of its connector claims that has less than half its lease left, to a full lease from
the call, journaled ``claim.renewed`` with ``via: connector_call`` (the half-life rule itself is the domain's, in
``test_claim_leases``).

The lease runs on the database's clock, so the quiet minutes pass by hand: the claim's ``lease_end`` is moved to
where they would leave it, and the server's own call does the rest. A call renews its session, and with it the
session's claims, at most once every 15 seconds on a replica, so the replica's clock moves past them too.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_session_call_throttle_served import Clock, beats
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.test_live_board_snapshot import call, connector_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

__all__ = ["beats"]

LEASE = dt.timedelta(minutes=60)  # the policy's default connector lease


async def chat_claim(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> tuple[str, str, uuid.UUID]:
    """Tom's Claude chat in the project, holding a question he researches (a named resource, so the claim has
    the connector lease): the chat's token, its session and the claim's id."""
    tom = await add_member(baton, organization, "Tom")
    chat = await issue(organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, tom))
    project = encode("prj", organization.project_id)
    session = (await call(application, chat, "baton_session", {"project": project}))["session"]["id"]
    question = {"resource": {"kind": "named", "named": "question:eu-pricing-de"}, "mode": "exclusive"}
    claim = (await call(application, chat, "baton_claim", {**question, "session": session}))["claim"]
    return chat, session, decode(claim["id"], "clm")


async def ends_in(baton: Any, org: Organization, claim_id: uuid.UUID, left: dt.timedelta) -> dt.datetime:
    """Move the claim's end to ``left`` from now on the database's clock, behind the server's back."""
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "UPDATE claims SET lease_end = now() + $3 WHERE org_id = $1 AND id = $2 RETURNING lease_end",
            org.id,
            claim_id,
            left,
        )


async def held(baton: Any, org: Organization, claim_id: uuid.UUID) -> tuple[str, dt.datetime, list[str]]:
    """The claim's lease class and end, and the ``via`` of each ``claim.renewed`` entry about it."""
    async with baton.transaction("baton_app", org.id) as connection:
        row = await connection.fetchrow(
            "SELECT lease_class, lease_end FROM claims WHERE org_id = $1 AND id = $2", org.id, claim_id
        )
        renewals = await connection.fetch(
            "SELECT payload->>'via' AS via FROM journal_entries "
            "WHERE org_id = $1 AND type = 'claim.renewed' AND subject_id = $2 ORDER BY recorded_at, seq",
            org.id,
            str(claim_id),
        )
    return row["lease_class"], row["lease_end"], [entry["via"] for entry in renewals]


async def test_a_chats_call_renews_its_claim_once_less_than_half_its_lease_is_left(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any, beats: Clock
) -> None:
    chat, session, claim_id = await chat_claim(application, organization, issue, baton)
    project = encode("prj", organization.project_id)
    moved = await ends_in(baton, organization, claim_id, dt.timedelta(minutes=20))
    beats.now += 15
    await call(application, chat, "baton_status", {"session": session, "project": project})
    lease_class, lease_end, renewals = await held(baton, organization, claim_id)
    assert lease_class == "connector"
    assert lease_end >= moved - dt.timedelta(minutes=20) + LEASE  # a full lease from the call, not from the grant
    assert renewals == ["connector_call"]
