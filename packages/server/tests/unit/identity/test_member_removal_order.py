"""A member's removal takes its locks in the order a replay of their delegated token takes them (C-BE-35).

A replay locks the delegation's row before its tokens. A removal that revoked the tokens first and the delegations
after would hold the token rows while waiting for the delegation a racing replay holds, and the replay would wait
for those token rows: a deadlock. The removal revokes the delegations first.
"""

import datetime as dt
import uuid
from collections.abc import Sequence

from baton_server.identity.application.people import MemberService
from baton_server.identity.domain.accounts import Delegation
from baton_server.identity.domain.tokens import RevocationReason, Token
from baton_server.shared.kernel.principal import OrgRole, Scope
from packages.server.tests.unit.identity.fakes import (
    ConsoleSessions,
    Delegations,
    Members,
    References,
    Teams,
    Tokens,
    active_member,
)
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG, World
from packages.server.tests.unit.shared.clock import START

BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")


class OrderedDelegations(Delegations):
    def __init__(self, world: World, order: list[str]) -> None:
        super().__init__(world.state)
        self.order = order

    async def revoke_for_member(self, org_id: uuid.UUID, member_id: uuid.UUID, at: dt.datetime) -> Sequence[uuid.UUID]:
        self.order.append("delegations")
        return await super().revoke_for_member(org_id, member_id, at)


class OrderedTokens(Tokens):
    def __init__(self, world: World, order: list[str]) -> None:
        super().__init__(world.state)
        self.order = order

    async def revoke_where(
        self, org_id: uuid.UUID, at: dt.datetime, reason: RevocationReason, **filters: uuid.UUID | None
    ) -> Sequence[Token]:
        self.order.append("tokens")
        return await super().revoke_where(org_id, at, reason, **filters)


async def test_removing_a_member_revokes_their_delegations_before_their_tokens() -> None:
    world = World()
    world.state.members[BEN] = active_member(ORG, BEN, START)
    delegation_id = uuid.uuid4()
    world.state.delegations[delegation_id] = Delegation(
        org_id=ORG,
        id=delegation_id,
        member_id=BEN,
        service_account_id=uuid.uuid4(),
        scopes=frozenset({Scope.READ}),
        project_ids=frozenset(),
        expires_at=START + dt.timedelta(days=29),
        created_at=START,
    )
    order: list[str] = []
    people = MemberService(
        Members(world.state),
        Teams(world.state),
        world.organizations,
        OrderedTokens(world, order),
        world.notifier,
        ConsoleSessions(world.state),
        OrderedDelegations(world, order),
        References(),
        world.authenticator,
        world.journal,
        world.facts,
        world.clock,
    )

    removed = await people.deactivate(
        world.console(OrgRole.ADMIN), BEN, successor_id=ANA, reason="Left the research team in December."
    )

    assert not removed.active
    assert order == ["delegations", "tokens"]
    assert world.state.delegations[delegation_id].revoked_at == world.clock.current
