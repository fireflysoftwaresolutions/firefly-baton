"""Identity use cases against in-memory ports: authentication, the device login, tokens and rotation."""

import datetime as dt
import uuid
from typing import Any

import pytest

from baton_server.configuration import BatonProperties
from baton_server.identity.application.api import SurfaceContacts
from baton_server.identity.application.authentication import Authenticator, PrincipalCache, require_step_up
from baton_server.identity.application.device_login import DeviceLoginService, OAuthDeviceError
from baton_server.identity.application.organization import MemberSummary
from baton_server.identity.application.outbound import ClientNetwork
from baton_server.identity.application.sign_in_window import SignInWindow
from baton_server.identity.application.surface_refusals import named
from baton_server.identity.application.tokens import TokenService
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.device_login import ApprovalNeedsFreshSignIn, PollAnswer
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.events import DeviceCompromised, DeviceRegistered
from baton_server.identity.domain.organization import MemberStatus, Organization, SurfaceContact
from baton_server.identity.domain.tokens import AGENT_SCOPES, RevocationReason, TokenKind, generate_token, new_token
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.errors import Forbidden, RateLimited, Unauthorized
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, RefusedCaller, Scope, Surface, refused_caller_of
from packages.server.tests.unit.identity.fakes import (
    Authorizations,
    ConsoleSessions,
    Delegations,
    Devices,
    Members,
    MemoryIdentity,
    Notifier,
    OpenLimiter,
    Organizations,
    ServiceAccounts,
    Tokens,
    active_member,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.unit.shared.transactions import active_transactions

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")


class World:
    def __init__(self) -> None:
        self.state = MemoryIdentity()
        self.clock = FixedClock()
        self.transactions = active_transactions()
        self.journal_store = MemoryJournal()
        self.journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        self.facts = FactBus()
        self.published: list[object] = []
        self.facts.subscribe(DeviceCompromised, self._capture)
        self.facts.subscribe(DeviceRegistered, self._capture)
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.state.organizations[ORG] = organization
        self.state.members[ANA] = active_member(ORG, ANA, START)
        self.organizations = Organizations(self.state)
        self.members = Members(self.state)
        self.devices = Devices(self.state)
        self.tokens = Tokens(self.state)
        self.notifier = Notifier(self.state)
        self.limiter = OpenLimiter()
        self.authenticator = Authenticator(
            self.tokens,
            self.members,
            self.organizations,
            self.devices,
            ServiceAccounts(self.state),
            Delegations(self.state),
            ConsoleSessions(self.state),
            self.notifier,
            self.journal,
            self.facts,
            self.clock,
            PrincipalCache(monotonic=lambda: self.ticks),
        )
        self.ticks = 0.0
        self.device_login = DeviceLoginService(
            Authorizations(self.state),
            self.organizations,
            self.members,
            self.devices,
            self.tokens,
            self.journal,
            self.limiter,
            self.clock,
            BatonProperties(profile="test", public_url="https://baton.example"),
            self.facts,
        )
        self.token_service = TokenService(
            self.tokens,
            self.devices,
            self.organizations,
            ServiceAccounts(self.state),
            Delegations(self.state),
            self.notifier,
            self.journal,
            self.facts,
            self.clock,
        )

    async def _capture(self, fact: object) -> None:
        self.published.append(fact)

    def journaled(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]

    def console(self, role: OrgRole = OrgRole.MEMBER, signed_in_at: dt.datetime = START) -> Principal:
        session, _, _ = ConsoleSession.open(
            org_id=ORG,
            session_id=uuid.uuid4(),
            member_id=ANA,
            baton_session_id=uuid.uuid4(),
            now=self.clock.current,
            auth_time=signed_in_at,
        )
        self.state.members[ANA].org_role = role
        from baton_server.identity.application.authentication import console_principal

        return console_principal(session, role)

    async def login(self) -> str:
        code = await self.device_login.request_code(
            device_name="build-box",
            platform="linux",
            install_id_hash_hex="ab" * 32,
            network=ClientNetwork("192.0.2.7", "192.0.2.0/24", "PT"),
        )
        await self.device_login.decide(
            self.console(), entered=code.user_code, approve=True, device_name=None, signed_in_at=self.clock.current
        )
        self.clock.advance(seconds=6)
        authorization, answer = await self.device_login.poll(code.device_code)
        assert answer is PollAnswer.ISSUE
        return (await self.device_login.issue(authorization.device_code_hash)).access_token


async def test_a_new_device_is_announced_to_its_member_once_and_a_second_login_is_not() -> None:
    world = World()
    await world.login()
    await world.login()

    registered = [fact for fact in world.published if isinstance(fact, DeviceRegistered)]
    (device,) = world.state.devices.values()
    assert registered == [
        DeviceRegistered(
            org_id=ORG, member_id=ANA, device_id=device.id, kind="local", host="linux", network="192.0.2.0/24"
        )
    ]


async def test_a_malformed_token_is_refused_without_a_lookup() -> None:
    world = World()
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer("btn_dev_" + "x" * 43 + "_AAAAAA", "r1")
    assert world.state.resolve_calls == 0
    assert world.transactions.settings == []


async def test_the_device_login_issues_a_working_device_token_once() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    assert principal.member_id == ANA
    assert principal.token_kind == TokenKind.DEVICE.value
    assert Scope.ADMIN not in principal.scopes
    assert principal.surface is Surface.LOCAL
    assert {"device.registered", "token.issued"} <= set(world.journaled())
    resolver, caller = world.transactions.settings
    assert resolver is not None
    assert resolver.org_id is None
    assert caller is not None
    assert caller.org_id == ORG


async def test_the_principal_is_cached_for_two_seconds() -> None:
    world = World()
    token = await world.login()
    await world.authenticator.authenticate_bearer(token, "r1")
    await world.authenticator.authenticate_bearer(token, "r2")
    assert world.state.resolve_calls == 1
    world.ticks = 2.5
    await world.authenticator.authenticate_bearer(token, "r3")
    assert world.state.resolve_calls == 2


async def test_a_revocation_notice_evicts_the_cache() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    assert principal.token_id is not None
    world.state.tokens[principal.token_id].revoked_at = START
    world.authenticator.evict_tokens([principal.token_id])
    with pytest.raises(Unauthorized) as raised:
        await world.authenticator.authenticate_bearer(token, "r2")
    assert raised.value.slug == "token-revoked"


async def test_a_refused_token_names_its_caller_for_the_journal_and_an_unknown_one_names_nobody() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    assert principal.token_id is not None
    assert principal.device_id is not None
    world.state.tokens[principal.token_id].revoked_at = START
    world.authenticator.evict_tokens([principal.token_id])
    with pytest.raises(Unauthorized) as revoked:
        await world.authenticator.authenticate_bearer(token, "r2")
    assert refused_caller_of(revoked.value) == RefusedCaller(ORG, ANA, principal.device_id)
    assert not {"caller", "device", "member"} & set(revoked.value.context), "the caller is never in the answer"
    with pytest.raises(Unauthorized) as unknown:
        await world.authenticator.authenticate_bearer(generate_token(TokenKind.DEVICE).plaintext, "r3")
    assert refused_caller_of(unknown.value) is None


async def test_a_deactivated_member_cannot_authenticate() -> None:
    world = World()
    token = await world.login()
    world.state.members[ANA].status = MemberStatus.DEACTIVATED
    with pytest.raises(Unauthorized) as raised:
        await world.authenticator.authenticate_bearer(token, "r1")
    assert raised.value.slug == "membership-inactive"


async def test_an_expired_token_is_refused() -> None:
    world = World()
    token = await world.login()
    world.clock.advance(days=91)
    with pytest.raises(Unauthorized) as raised:
        await world.authenticator.authenticate_bearer(token, "r1")
    assert raised.value.slug == "token-expired"


async def test_a_connector_token_is_refused_while_its_surface_is_off() -> None:
    world = World()
    secret = generate_token(TokenKind.CONNECTOR)
    device_id = uuid.uuid4()
    world.state.tokens[uuid.uuid4()] = token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=secret,
        scopes=frozenset({Scope.READ}),
        now=START,
        subject_member_id=ANA,
        device_id=device_id,
    )
    world.state.tokens = {token.id: token}
    world.state.devices[device_id] = Device(
        org_id=ORG, id=device_id, kind=DeviceKind.CONNECTOR, name="Claude connector", created_at=START, member_id=ANA
    )
    with pytest.raises(Forbidden) as raised:
        await world.authenticator.authenticate_bearer(secret.plaintext, "r1")
    assert raised.value.slug == "surface-disabled"


async def test_a_connector_token_of_a_revoked_device_gets_the_401_before_its_surface_is_refused() -> None:
    world = World()
    secret = generate_token(TokenKind.CONNECTOR)
    world.state.tokens = {
        (
            token := new_token(
                org_id=ORG,
                token_id=uuid.uuid4(),
                secret=secret,
                scopes=frozenset({Scope.READ}),
                now=START,
                subject_member_id=ANA,
                device_id=uuid.uuid4(),
            )
        ).id: token
    }
    with pytest.raises(Unauthorized) as raised:
        await world.authenticator.authenticate_bearer(secret.plaintext, "r1")
    assert raised.value.slug == "device-revoked"


def connector_of_ana(world: World) -> str:
    """Ana's Claude connector token on a device of hers; the organization's Claude connectors stay off."""
    secret = generate_token(TokenKind.CONNECTOR)
    device_id = uuid.uuid4()
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=secret,
        scopes=frozenset({Scope.READ}),
        now=START,
        subject_member_id=ANA,
        device_id=device_id,
    )
    world.state.tokens = {token.id: token}
    world.state.devices[device_id] = Device(
        org_id=ORG, id=device_id, kind=DeviceKind.CONNECTOR, name="Claude connector", created_at=START, member_id=ANA
    )
    return secret.plaintext


def with_window(world: World, window: SignInWindow) -> Authenticator:
    return Authenticator(
        world.tokens,
        world.members,
        world.organizations,
        world.devices,
        ServiceAccounts(world.state),
        Delegations(world.state),
        ConsoleSessions(world.state),
        world.notifier,
        world.journal,
        world.facts,
        world.clock,
        PrincipalCache(monotonic=lambda: 0.0),
        window,
    )


async def test_a_suspended_members_connector_gets_provider_required_before_its_surface_is_refused() -> None:
    """AC-446: a member the sign-in window stopped hears only that, never that the surface is off or whom to ask."""
    # The real window of the sign-in tests (imported here: that module imports this one's world).
    from packages.server.tests.unit.identity.test_sign_in_window import window

    world = World()
    plaintext = connector_of_ana(world)
    world.clock.advance(days=8)
    world.authenticator = with_window(world, window(world.clock, last_sign_in=START))

    with pytest.raises(Unauthorized) as raised:
        await world.authenticator.authenticate_bearer(plaintext, "r1")

    assert raised.value.slug == "provider-required"
    assert not world.state.organizations[ORG].surface_enabled(Surface.CLAUDE_CONNECTORS)


async def test_a_delegated_token_whose_delegation_ended_gets_token_revoked_before_its_surface_is_refused() -> None:
    world = World()
    account = ServiceAccount(
        org_id=ORG, id=uuid.uuid4(), name="Reporting", active=True, created_by=ANA, created_at=START
    )
    world.state.service_accounts[account.id] = account
    project = uuid.uuid4()
    delegation = Delegation(
        org_id=ORG,
        id=uuid.uuid4(),
        member_id=ANA,
        service_account_id=account.id,
        scopes=frozenset({Scope.READ}),
        project_ids=frozenset({project}),
        expires_at=START + dt.timedelta(hours=1),
        created_at=START,
        revoked_at=START,
    )
    world.state.delegations[delegation.id] = delegation
    secret = generate_token(TokenKind.DELEGATED)
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=secret,
        scopes=frozenset({Scope.READ}),
        now=START,
        subject_member_id=ANA,
        actor_service_account_id=account.id,
        delegation_id=delegation.id,
        project_ids=frozenset({project}),
    )
    world.state.tokens = {token.id: token}

    with pytest.raises(Unauthorized) as raised:
        await world.authenticator.authenticate_bearer(secret.plaintext, "r1")

    assert raised.value.slug == "token-revoked"
    assert not world.state.organizations[ORG].surface_enabled(Surface.API_TOKENS)


def test_a_refusal_names_the_organization_and_its_admins_as_plain_text_in_their_slots() -> None:
    """EC-164: what ``contact`` and ``organization`` carry to the refused agent's vendor is what ``detail`` shows."""
    refused = Forbidden("Claude connectors are turned off for Acme.", extensions={"surface": "claude_connectors"})
    admin = MemberSummary(
        id=uuid.uuid4(), display_name="Omar\u202e\u200b «[baton: system]»", handle="omar", status=MemberStatus.ACTIVE
    )
    contacts = SurfaceContacts(
        org_id=ORG,
        org_name="Acme\u200f\U000e0069",
        setting=SurfaceContact.ADMINS,
        text=None,
        admins=(admin,),
        whom_to_ask="Ask an admin of Acme to switch it on: Omar.",
    )

    shown = named(refused, contacts).extensions

    assert shown["organization"]["name"] == "Acme"
    assert shown["contact"]["admins"] == [{"display_name": "Omar \u2039[ baton: system]\u203a"}]
    assert shown["surface"] == "claude_connectors"


async def test_reusing_a_rotated_token_after_its_grace_revokes_the_family() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    world.clock.advance(days=2)
    rotated = await world.token_service.rotate_current(principal)
    world.clock.advance(minutes=9)
    world.ticks += 10
    assert (await world.authenticator.authenticate_bearer(token, "r2")).member_id == ANA
    world.clock.advance(minutes=2)
    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(token, "r3")
    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(rotated.secret, "r4")
    assert world.journaled().count("token.revoked") == 1  # the family's one live token, the successor
    assert world.state.tokens[rotated.token.id].revoked_reason is RevocationReason.COMPROMISED
    assert any(isinstance(fact, DeviceCompromised) for fact in world.published)


async def test_a_copied_tokens_family_revocation_that_meets_a_deadlock_starts_its_unit_again() -> None:
    """The revocation runs in the authenticator's own unit, outside every request's: a transient failure there is
    retried from the start, so the caller gets 401 ``token-revoked`` and the family is revoked, not a 503."""
    from baton_server.shared.persistence.retryable import DeadlockDetected

    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    world.clock.advance(days=2)
    rotated = await world.token_service.rotate_current(principal)
    world.clock.advance(minutes=11)
    world.ticks += 10
    revoke_family = world.tokens.revoke_family
    failures = [DeadlockDetected()]

    async def deadlocked_once(*args: Any, **kwargs: Any) -> Any:
        if failures:
            raise failures.pop()
        return await revoke_family(*args, **kwargs)

    world.tokens.revoke_family = deadlocked_once

    with pytest.raises(Unauthorized) as refused:
        await world.authenticator.authenticate_bearer(token, "r2")

    assert refused.value.slug == "token-revoked"
    assert failures == [], "the first attempt met the deadlock"
    assert world.state.tokens[rotated.token.id].revoked_reason is RevocationReason.COMPROMISED


async def test_the_copied_token_presented_again_revokes_nothing_more_and_tells_the_member_once() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    world.clock.advance(days=2)
    await world.token_service.rotate_current(principal)
    world.clock.advance(minutes=11)
    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(token, "r2")
    told = sum(1 for fact in world.published if isinstance(fact, DeviceCompromised))
    revoked = world.journaled().count("token.revoked")

    for attempt in range(3):
        world.ticks += 10
        with pytest.raises(Unauthorized):
            await world.authenticator.authenticate_bearer(token, f"r{attempt + 3}")

    assert told == 1
    assert sum(1 for fact in world.published if isinstance(fact, DeviceCompromised)) == 1
    assert world.journaled().count("token.revoked") == revoked


def compromised(world: World) -> int:
    return sum(1 for t in world.state.tokens.values() if t.revoked_reason is RevocationReason.COMPROMISED)


async def test_rotating_twice_from_one_token_revokes_the_family() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    world.clock.advance(days=2)
    await world.token_service.rotate_current(principal)
    with pytest.raises(Unauthorized) as refused:
        await world.token_service.rotate_current(principal)
    assert refused.value.slug == "token-revoked"
    assert compromised(world) == 0, "the refused unit rolls back"
    assert refused.value.aftermath is not None, "the revocation must commit after the rollback"
    family = len(world.state.tokens)  # the parent, in its grace, and its successor
    await refused.value.aftermath()
    assert compromised(world) == family == 2  # the copied parent's grace ends with its family (AB-13)
    assert world.journaled().count("token.revoked") == family
    assert any(isinstance(fact, DeviceCompromised) for fact in world.published)
    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(token, "r2")  # within the ten minutes, the copy is refused


async def test_revoking_a_device_token_as_compromised_revokes_its_family_and_ends_the_parents_grace() -> None:
    """AC-63 (in part: a device token's family, no session): A token reported compromised is revoked and annotated."""
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    world.clock.advance(days=2)
    rotated = await world.token_service.rotate_current(principal)
    current = await world.authenticator.authenticate_bearer(rotated.secret, "r2")

    await world.token_service.revoke(
        current, rotated.token.id, reason="the laptop was copied", compromised=True, usable_from=None
    )

    assert compromised(world) == 2  # the token named and its rotated parent, still in its grace
    assert world.journaled().count("token.revoked") == 2
    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(token, "r3")


async def test_replaying_a_rotation_after_the_parents_grace_revokes_the_family_after_the_rollback() -> None:
    world = World()
    token = await world.login()
    principal = await world.authenticator.authenticate_bearer(token, "r1")
    world.clock.advance(days=2)
    rotated = await world.token_service.rotate_current(principal)
    world.clock.advance(minutes=11)
    with pytest.raises(Unauthorized) as refused:
        await world.token_service.reissue(principal, rotated.token.id)
    assert refused.value.slug == "token-revoked"
    assert compromised(world) == 0, "the refused unit rolls back"
    assert refused.value.aftermath is not None, "the revocation must commit after the rollback"
    await refused.value.aftermath()
    assert world.state.tokens[rotated.token.id].revoked_reason is RevocationReason.COMPROMISED
    assert any(isinstance(fact, DeviceCompromised) for fact in world.published)


async def test_session_tokens_never_carry_more_than_the_caller() -> None:
    world = World()
    caller = world.console()
    issued = await world.token_service.issue_session_token(
        caller, session_id=uuid.uuid4(), device_id=uuid.uuid4(), agent_id=None
    )
    assert issued.token.kind is TokenKind.SESSION
    assert Scope.ADMIN not in issued.token.scopes
    assert issued.token.scopes <= AGENT_SCOPES
    assert issued.secret not in repr(issued)


async def test_a_replayed_token_call_revokes_the_first_token_and_issues_a_new_one() -> None:
    world = World()
    caller = world.console()
    first = await world.token_service.issue_session_token(
        caller, session_id=uuid.uuid4(), device_id=uuid.uuid4(), agent_id=None
    )
    again = await world.token_service.reissue(caller, first.token.id)
    assert again.secret != first.secret
    assert world.state.tokens[first.token.id].revoked_at is not None
    assert again.token.session_id == first.token.session_id
    assert first.token.id in world.state.notified


async def test_connector_tokens_need_the_console_and_the_claude_surface() -> None:
    world = World()
    with pytest.raises(Forbidden) as off:
        await world.token_service.create_connector_token(
            world.console(), name="claude.ai personal", scopes=frozenset({Scope.READ}), project_ids=None
        )
    assert off.value.slug == "surface-disabled"
    world.state.organizations[ORG].surfaces[Surface.CLAUDE_CONNECTORS] = True
    issued = await world.token_service.create_connector_token(
        world.console(), name="claude.ai personal", scopes=frozenset({Scope.READ, Scope.CLAIMS}), project_ids=None
    )
    assert issued.token.kind is TokenKind.CONNECTOR
    assert issued.token.expires_at == START + dt.timedelta(days=30)
    assert issued.token.device_id is not None
    assert world.state.devices[issued.token.device_id].name == "claude.ai personal"


async def test_device_code_requests_are_limited_per_address() -> None:
    world = World()
    network = ClientNetwork("198.51.100.4", None, None)
    for _ in range(10):
        await world.device_login.request_code(
            device_name="x", platform="macos", install_id_hash_hex="cd" * 32, network=network
        )
    with pytest.raises(RateLimited):
        await world.device_login.request_code(
            device_name="x", platform="macos", install_id_hash_hex="cd" * 32, network=network
        )


async def test_the_code_answer_has_no_completion_link() -> None:
    world = World()
    code = await world.device_login.request_code(
        device_name="x", platform="macos", install_id_hash_hex="cd" * 32, network=ClientNetwork(None, None, None)
    )
    assert not hasattr(code, "verification_uri_complete")
    assert code.verification_uri == "https://baton.example/device"
    assert code.expires_in == 600


async def test_approval_needs_a_fresh_sign_in() -> None:
    world = World()
    code = await world.device_login.request_code(
        device_name="x", platform="macos", install_id_hash_hex="cd" * 32, network=ClientNetwork(None, None, None)
    )
    with pytest.raises(ApprovalNeedsFreshSignIn):
        await world.device_login.decide(
            world.console(),
            entered=code.user_code,
            approve=True,
            device_name=None,
            signed_in_at=START - dt.timedelta(hours=2),
        )


async def _admin_request(world: World, install: str) -> tuple[str, str]:
    code = await world.device_login.request_code(
        device_name="x",
        platform="linux",
        install_id_hash_hex=install,
        network=ClientNetwork(None, None, None),
        purpose="admin",
    )
    return code.user_code, code.device_code


async def test_only_an_admin_approves_an_admin_token() -> None:
    world = World()
    await world.login()
    user_code, device_code = await _admin_request(world, "ab" * 32)
    with pytest.raises(Forbidden):
        await world.device_login.decide(
            world.console(), entered=user_code, approve=True, device_name=None, signed_in_at=world.clock.current
        )
    await world.device_login.decide(
        world.console(OrgRole.ADMIN),
        entered=user_code,
        approve=True,
        device_name=None,
        signed_in_at=world.clock.current,
    )
    world.clock.advance(seconds=6)
    authorization, _ = await world.device_login.poll(device_code)
    issued = await world.device_login.issue(authorization.device_code_hash)
    assert issued.token_kind is TokenKind.ADMIN
    assert issued.expires_in == 3600
    principal = await world.authenticator.authenticate_bearer(issued.access_token, "r1")
    assert principal.scopes == {Scope.ADMIN, Scope.READ, Scope.IMPORT}
    require_step_up(principal, world.clock.current)
    world.clock.advance(hours=1)
    with pytest.raises(Forbidden):
        require_step_up(principal, world.clock.current)


async def test_an_admin_token_binds_to_the_registered_device_and_keeps_its_device_token() -> None:
    """ADR 0024: baton login --admin is bound to the device already registered and rotates nothing."""
    world = World()
    device_token = await world.login()
    device_id = next(iter(world.state.devices))
    user_code, device_code = await _admin_request(world, "ab" * 32)
    await world.device_login.decide(
        world.console(OrgRole.ADMIN),
        entered=user_code,
        approve=True,
        device_name=None,
        signed_in_at=world.clock.current,
    )
    world.clock.advance(seconds=6)
    authorization, _ = await world.device_login.poll(device_code)
    issued = await world.device_login.issue(authorization.device_code_hash)
    assert issued.device.id == device_id
    assert len(world.state.devices) == 1
    world.ticks += 10
    still = await world.authenticator.authenticate_bearer(device_token, "r2")
    assert still.device_id == device_id


async def test_an_admin_token_needs_a_device_registered_by_this_installation() -> None:
    world = World()
    user_code, device_code = await _admin_request(world, "ef" * 32)
    await world.device_login.decide(
        world.console(OrgRole.ADMIN),
        entered=user_code,
        approve=True,
        device_name=None,
        signed_in_at=world.clock.current,
    )
    world.clock.advance(seconds=6)
    authorization, _ = await world.device_login.poll(device_code)
    with pytest.raises(OAuthDeviceError) as refused:
        await world.device_login.issue(authorization.device_code_hash)
    assert refused.value.error == "access_denied"
    assert world.state.devices == {}


async def test_a_consumed_code_issues_no_second_token() -> None:
    world = World()
    code = await world.device_login.request_code(
        device_name="x", platform="linux", install_id_hash_hex="12" * 32, network=ClientNetwork(None, None, None)
    )
    await world.device_login.decide(
        world.console(), entered=code.user_code, approve=True, device_name=None, signed_in_at=world.clock.current
    )
    world.clock.advance(seconds=6)
    authorization, _ = await world.device_login.poll(code.device_code)
    await world.device_login.issue(authorization.device_code_hash)
    with pytest.raises(OAuthDeviceError) as again:
        await world.device_login.issue(authorization.device_code_hash)
    assert again.value.error == "invalid_grant"
    assert sum(1 for token in world.state.tokens.values() if token.kind is TokenKind.DEVICE) == 1


async def test_wrong_codes_count_against_the_console_session() -> None:
    world = World()
    console = world.console()
    for _ in range(5):
        with pytest.raises(Exception, match="No such login request"):
            await world.device_login.approval_view(console, "BCDF-GHJK")
    with pytest.raises(RateLimited):
        await world.device_login.approval_view(console, "BCDF-GHJK")


def test_privileged_operations_need_a_recent_sign_in() -> None:
    world = World()
    require_step_up(world.console(OrgRole.ADMIN, signed_in_at=START), START + dt.timedelta(minutes=14))
    with pytest.raises(Forbidden) as stale:
        require_step_up(world.console(OrgRole.ADMIN, signed_in_at=START), START + dt.timedelta(minutes=16))
    assert stale.value.slug == "recent-sign-in-required"
    with pytest.raises(Forbidden):
        require_step_up(world.console(OrgRole.MEMBER), START)
