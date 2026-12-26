"""The callback of a provider test (ADR 0049 decision 7, ADR 0052 decision 4, D320, D341, D346, D352).

A test's login attempt binds the organization, the provider, the admin who started it and the test, and its
``state`` is single use. The callback reads the settings under test and opens their secret in the organization's
unit, exchanges the code outside any unit, then checks the ID token against database time (a fresh sign-in, within 5
minutes) and records the result in the organization's unit:

- what arrived (the admin's own claims, personal data, deleted with the test 24 hours after it ended);
- what a sign-in with that identity would do: the member it is linked to, else how it would join (an invitation, a
  verified domain, a mapped group, nobody, or ``link_required`` when an active or deactivated member holds its
  verified email), and the teams its groups map to;
- a pass at the version it started at counts for turning the provider on, and a pass of staged settings that are
  still the ones saved applies them (their own secret sealed again under ``client_secret`` first).

A test signs nobody in and links nobody. ``identity_provider.tested`` never carries the claims.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import (
    OrganizationProviderClient,
    ProviderStep,
    ProviderStepFailed,
    RefusedBy,
    SecretSealer,
)
from baton_server.identity.application.ports import (
    GroupMappingStore,
    IdentityProviderRepository,
    InvitationRepository,
    MemberIdentityRepository,
    MemberRepository,
    ProviderTestState,
    ProviderTestStore,
    TeamRepository,
    VerifiedDomainRepository,
)
from baton_server.identity.domain.console import LoginAttempt, LoginPurpose
from baton_server.identity.domain.joining import JoinRoute, joining
from baton_server.identity.domain.providers import CheckedIdentity, GroupsState, ProviderRefusal, check_sign_in
from baton_server.identity.domain.sign_in_policy import (
    IdentityProvider,
    ProviderStatus,
    SecretField,
    SecretUnreadable,
    SettingsUnderTest,
)
from baton_server.identity.domain.teams import TeamRole
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.text import sanitize_inline

_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_STEPS = (
    ProviderStep.DISCOVERY,
    ProviderStep.KEYS,
    ProviderStep.SIGN_IN,
    ProviderStep.TOKEN,
    ProviderStep.ID_TOKEN,
    ProviderStep.CLAIMS,
)


@dataclass(frozen=True, slots=True)
class TestUnderWay:
    """What the callback needs between its units: the settings under test and their opened secret."""

    __test__ = False  # not a pytest class

    attempt: LoginAttempt
    provider: IdentityProvider
    of: SettingsUnderTest
    version: int
    client_secret: str


def steps_until(failed: ProviderStep | None, message: str | None, code: str | None) -> list[dict[str, Any]]:
    """Every step in order: passed up to the failed one, which carries baton's words and the provider's code, and
    skipped after it; all passed when ``failed`` is None."""
    steps: list[dict[str, Any]] = []
    seen_failure = False
    for step in _STEPS:
        if seen_failure:
            steps.append({"step": step.value, "outcome": "skipped", "message": None, "provider_code": None})
        elif step is failed:
            seen_failure = True
            steps.append({"step": step.value, "outcome": "failed", "message": message, "provider_code": code})
        else:
            steps.append({"step": step.value, "outcome": "passed", "message": None, "provider_code": None})
    return steps


def provider_error_code(error: str) -> str | None:
    """The provider's ``error`` parameter as a test step's ``provider_code``: code-shaped, at most 64 characters,
    through ``sanitize_inline()``; anything else is dropped (ADR 0049 decision 7)."""
    if not _CODE.fullmatch(error):
        return None
    return sanitize_inline(error, 64)


def arrived_of(identity: CheckedIdentity) -> dict[str, Any]:
    overage = identity.groups_state is GroupsState.OVERAGE
    groups: list[str] | None
    if identity.groups_state is GroupsState.PRESENT and identity.groups is not None:
        groups = list(identity.groups)
    elif overage:
        groups = []
    else:
        groups = None
    return {
        "issuer": identity.issuer,
        "subject": identity.subject,
        "email": identity.email,
        "email_verified": identity.email_verified,
        "name": identity.name,
        "groups": groups,
        "groups_overage": overage,
        "hosted_domain": identity.hosted_domain,
        "second_factor": None,
    }


@service
class ProviderTestCallbacks:
    def __init__(
        self,
        providers: IdentityProviderRepository,
        tests: ProviderTestStore,
        identities: MemberIdentityRepository,
        members: MemberRepository,
        invitations: InvitationRepository,
        domains: VerifiedDomainRepository,
        mappings: GroupMappingStore,
        teams: TeamRepository,
        sealer: SecretSealer,
        client: OrganizationProviderClient,
        journal: Journal,
        clock: DatabaseClock,
        properties: BatonProperties,
    ) -> None:
        self._providers = providers
        self._tests = tests
        self._identities = identities
        self._members = members
        self._invitations = invitations
        self._domains = domains
        self._mappings = mappings
        self._teams = teams
        self._sealer = sealer
        self._client = client
        self._journal = journal
        self._clock = clock
        self._redirect_uri = properties.callback_uri

    async def under_way(self, attempt: LoginAttempt) -> TestUnderWay | None:
        """In the test's organization's read-only unit: the waiting test and its settings, with their secret opened;
        None when the test ended or the provider was removed (the callback then shows the problem, D346)."""
        if attempt.purpose is not LoginPurpose.TEST or attempt.org_id is None or attempt.target_id is None:
            raise ValueError("not a test's attempt")
        test = await self._tests.get(attempt.org_id, attempt.target_id)
        stored = await self._providers.get(attempt.org_id, attempt.provider_id) if attempt.provider_id else None
        if test is None or stored is None or test.state is not ProviderTestState.WAITING_FOR_SIGN_IN:
            return None
        provider = stored.provider
        connection = provider.staged if test.of is SettingsUnderTest.STAGED else provider.live
        if provider.status is ProviderStatus.REMOVED or connection is None:
            return None
        try:
            secret = self._sealer.open(connection.secret, org_id=provider.org_id, provider_id=provider.id)
        except SecretUnreadable:
            secret = ""
        return TestUnderWay(attempt, provider, test.of, test.provider_version, secret)

    async def exchange(self, under_way: TestUnderWay, code: str, iss: str | None) -> Mapping[str, Any]:
        """Outside any unit: the code exchange and the signature check, with the settings under test."""
        connection = under_way.provider.staged if under_way.of is SettingsUnderTest.STAGED else under_way.provider.live
        if connection is None:
            raise Unauthorized("The provider's settings changed during the test.")
        if not under_way.client_secret:
            raise ProviderStepFailed(
                ProviderStep.TOKEN,
                "baton cannot open this provider's client secret. Enter the secret again.",
                refused_by=RefusedBy.TOKEN_REQUEST,
                setting="client_secret",
            )
        return await self._client.sign_in(
            under_way.provider.id,
            connection.settings,
            client_secret=under_way.client_secret,
            code=code,
            code_verifier=under_way.attempt.code_verifier,
            redirect_uri=self._redirect_uri,
            iss=iss,
        )

    async def record(
        self,
        under_way: TestUnderWay,
        claims: Mapping[str, Any] | None,
        failure: ProviderStepFailed | None,
    ) -> uuid.UUID:
        """In the organization's unit: check the claims, record the result, apply staged settings on a pass, and
        journal ``identity_provider.tested``; answers the test id."""
        attempt = under_way.attempt
        org_id, test_id = attempt.org_id, attempt.target_id
        if org_id is None or test_id is None or attempt.member_id is None:
            raise ValueError("not a test's attempt")
        now = await self._clock.now()
        stored = await self._providers.lock(org_id, under_way.provider.id)
        provider = stored.provider if stored is not None else None
        connection = None
        if provider is not None:
            connection = provider.staged if under_way.of is SettingsUnderTest.STAGED else provider.live
        identity: CheckedIdentity | None = None
        failed_step: ProviderStep | None = failure.step if failure is not None else None
        message = failure.message if failure is not None else None
        code = failure.provider_code if failure is not None else None
        if failure is None and claims is not None and connection is not None:
            try:
                identity = check_sign_in(claims, settings=connection.settings, nonce=attempt.nonce, now=now, fresh=True)
            except ProviderRefusal as refusal:
                failed_step = ProviderStep(refusal.step.value)
                message = str(refusal)
        elif failure is None:
            failed_step, message = ProviderStep.SIGN_IN, "The provider's settings changed during the test."
        applied = False
        arrived = would = None
        if identity is not None and provider is not None:
            arrived = arrived_of(identity)
            would = await self._would(org_id, provider, identity)
            previous = provider.version
            applied = provider.test_passed(test_id=test_id, of=under_way.of, tested_version=under_way.version, now=now)
            if provider.reseal_staged_secret and provider.live is not None:
                secret = self._sealer.reseal(
                    provider.live.secret, org_id=org_id, provider_id=provider.id, to_field=SecretField.CLIENT_SECRET
                )
                provider.live = replace(provider.live, secret=secret)
                provider.reseal_staged_secret = False
            await self._providers.save(provider, previous)
        state = ProviderTestState.PASSED if identity is not None else ProviderTestState.FAILED
        await self._tests.finish(
            org_id,
            test_id,
            state=state,
            steps=steps_until(failed_step, message, code),
            arrived=arrived,
            would=would,
            applied=applied,
        )
        payload: dict[str, Any] = {"test": str(test_id), "of": under_way.of.value, "outcome": state.value}
        if failed_step is not None:
            payload["failed_step"] = failed_step.value
        payload["applied"] = applied
        attribution = Attribution(
            org_id=org_id, trust=TrustLevel.CONSOLE, member_id=attempt.member_id, device_label=DeviceLabel.WEB_CONSOLE
        )
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft("identity_provider.tested", "identity_provider", under_way.provider.id, payload)],
            attribution,
        )
        return test_id

    async def _would(self, org_id: uuid.UUID, provider: IdentityProvider, identity: CheckedIdentity) -> dict[str, Any]:
        """``IdentityProviderTest.would``: the member it reaches, else how it would join, and the mapped teams."""
        linked = await self._identities.find(org_id, provider.id, identity.issuer, identity.subject)
        member_ref = None
        if linked is not None:
            member = await self._members.get(org_id, linked.member_id)
            if member is not None:
                member_ref = {"id": encode("mbr", member.id), "display_name": member.display_name}
        mappings = await self._mappings.list(org_id, provider.id)
        present = set(identity.groups or ()) if identity.groups_state is GroupsState.PRESENT else set()
        wanted: dict[uuid.UUID, TeamRole] = {}
        for mapping in mappings:
            if mapping.group_value in present and wanted.get(mapping.team_id) is not TeamRole.LEAD:
                wanted[mapping.team_id] = mapping.role
        teams: list[dict[str, Any]] = []
        for team_id, role in sorted(wanted.items(), key=lambda item: str(item[0])):
            team = await self._teams.get(org_id, team_id)
            if team is not None:
                teams.append({"team": {"id": encode("team", team.id), "name": team.name}, "role": role.value})
        join: str | None = None
        if member_ref is None:
            verified = identity.verified_email
            invitation = (
                await self._invitations.find_open_for(
                    org_id, email=verified, issuer=identity.issuer, subject=identity.subject
                )
                if verified is not None
                else None
            )
            route = joining(
                identity,
                linked_member_id=None,
                invitation_id=invitation.id if invitation is not None else None,
                provider_accepted=True,
                joinable_domains=await self._domains.joinable(org_id),
                mapped_groups={mapping.group_value for mapping in mappings},
                organizations_own_provider=True,
            )
            join = route.route.value
            # D342, D352, D353: an active or deactivated member's verified email never makes a second member.
            if (
                route.route is not JoinRoute.NOBODY
                and verified is not None
                and await self._members.holding_email(org_id, verified)
            ):
                join = "link_required"
        return {"link_to": member_ref, "join": join, "teams": teams}
