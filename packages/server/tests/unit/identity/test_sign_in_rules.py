"""Joining, group sync, staged settings and the suspension window of organization sign-in (ADR 0049 decisions 5, 6,
7 and 10; R61.4, R61.6, R61.7, R61.10; D299, D303)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_server.identity.domain.group_sync import (
    CurrentMembership,
    GroupMapping,
    GroupSync,
    MembershipSource,
    TeamChange,
)
from baton_server.identity.domain.joining import JoinRoute, email_domain, joining
from baton_server.identity.domain.providers import CheckedIdentity, GroupsState, ProviderKind, ProviderSettings
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderIdentityTimes,
    ProviderStatus,
    SealedSecret,
    SecretField,
    SettingsUnderTest,
    Suspension,
    provider_name,
    suspension,
)
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from packages.server.tests.unit.shared.clock import START

MEMBER = uuid.UUID(int=1)
INVITATION = uuid.UUID(int=2)
RESEARCH, WRITING, DATA = uuid.UUID(int=10), uuid.UUID(int=11), uuid.UUID(int=12)


def identity(
    *,
    kind: ProviderKind = ProviderKind.OIDC,
    email: str | None = "ana@acme.example",
    verified: bool = True,
    groups: tuple[str, ...] | None = None,
    state: GroupsState = GroupsState.MISSING,
    hosted_domain: str | None = None,
) -> CheckedIdentity:
    return CheckedIdentity(
        kind=kind,
        issuer="https://id.acme.example",
        subject="ana",
        email=email,
        email_verified=verified,
        name="Ana",
        groups=groups,
        groups_state=state,
        auth_time=START,
        hosted_domain=hosted_domain,
    )


def join(person: CheckedIdentity, **options: object) -> JoinRoute:
    arguments: dict[str, object] = {
        "linked_member_id": None,
        "invitation_id": None,
        "provider_accepted": True,
        "joinable_domains": (),
        "mapped_groups": (),
        "organizations_own_provider": True,
    }
    arguments.update(options)
    return joining(person, **arguments).route  # type: ignore[arg-type]


# -- joining ---------------------------------------------------------------------------------------------------------


def test_a_linked_identity_is_its_member_whatever_else_matches() -> None:
    result = joining(
        identity(),
        linked_member_id=MEMBER,
        invitation_id=INVITATION,
        provider_accepted=True,
        joinable_domains=("acme.example",),
        mapped_groups=(),
        organizations_own_provider=True,
    )
    assert (result.route, result.member_id) == (JoinRoute.LINKED, MEMBER)


def test_an_invitation_needs_the_verified_email() -> None:
    assert join(identity(), invitation_id=INVITATION) is JoinRoute.INVITATION
    assert join(identity(verified=False), invitation_id=INVITATION) is JoinRoute.NOBODY


def test_nobody_joins_through_a_provider_the_organization_does_not_accept() -> None:
    assert (
        join(identity(), invitation_id=INVITATION, joinable_domains=("acme.example",), provider_accepted=False)
        is JoinRoute.NOBODY
    )


@pytest.mark.parametrize(
    ("email", "verified", "route"),
    [
        ("ana@acme.example", True, JoinRoute.DOMAIN),
        ("Ana@ACME.Example", True, JoinRoute.DOMAIN),
        ("ana@eu.acme.example", True, JoinRoute.NOBODY),
        ("ana@acme.example.evil", True, JoinRoute.NOBODY),
        ("ana@acme.example", False, JoinRoute.NOBODY),
        ("ana@acme.ex\u0430mple", True, JoinRoute.NOBODY),
    ],
)
def test_a_verified_domain_admits_its_own_verified_emails_only(email: str, verified: bool, route: JoinRoute) -> None:
    assert join(identity(email=email, verified=verified), joinable_domains=("acme.example",)) is route


def test_google_joins_by_domain_only_with_hd_equal_to_it() -> None:
    person = identity(kind=ProviderKind.GOOGLE_WORKSPACE, hosted_domain="acme.example")
    assert join(person, joinable_domains=("acme.example",)) is JoinRoute.DOMAIN
    other = identity(kind=ProviderKind.GOOGLE_WORKSPACE, email="ana@acme-labs.example", hosted_domain="acme.example")
    assert join(other, joinable_domains=("acme-labs.example",)) is JoinRoute.NOBODY


def test_a_mapped_group_admits_only_through_the_organizations_own_provider() -> None:
    person = identity(email=None, groups=("research",), state=GroupsState.PRESENT)
    assert join(person, mapped_groups=("research",)) is JoinRoute.GROUP
    assert join(person, mapped_groups=("research",), organizations_own_provider=False) is JoinRoute.NOBODY
    assert join(person, mapped_groups=("writing",)) is JoinRoute.NOBODY


def test_an_overage_admits_nobody_by_group() -> None:
    assert join(identity(email=None, state=GroupsState.OVERAGE), mapped_groups=("research",)) is JoinRoute.NOBODY


@pytest.mark.parametrize(
    ("email", "domain"),
    [
        ("ana@Acme.Example", "acme.example"),
        ("ana@straße.de", "xn--strae-oqa.de"),
        ("ana@acme.example.", "acme.example"),
        ("ana@-acme.example", None),
        ("ana@localhost", None),
        ("ana@acme..example", None),
        ("a@b@acme.example", None),
        ("ana@acme_x.example", None),
        (None, None),
    ],
)
def test_the_email_domain_form(email: str | None, domain: str | None) -> None:
    assert email_domain(email) == domain


# -- group sync ------------------------------------------------------------------------------------------------------

MAPPINGS = (
    GroupMapping("g-research", RESEARCH, TeamRole.MEMBER),
    GroupMapping("g-research-leads", RESEARCH, TeamRole.LEAD),
    GroupMapping("g-writing", WRITING, TeamRole.MEMBER),
)


def plan(
    current: tuple[CurrentMembership, ...],
    groups: tuple[str, ...] | None,
    *,
    state: GroupsState = GroupsState.PRESENT,
    leads: dict[uuid.UUID, int] | None = None,
) -> tuple[set[TeamChange], tuple[uuid.UUID, ...], bool]:
    result = GroupSync.plan(current, groups=groups, groups_state=state, mappings=MAPPINGS, lead_counts=leads or {})
    return set(result.changes), result.kept_last_lead, result.groups_unread


def test_present_groups_add_their_teams_and_lead_wins_over_member() -> None:
    changes, kept, unread = plan((), ("g-research", "g-research-leads", "g-writing", "g-unmapped"))
    assert changes == {TeamChange(RESEARCH, TeamRole.LEAD, None), TeamChange(WRITING, TeamRole.MEMBER, None)}
    assert (kept, unread) == ((), False)


def test_a_manual_membership_never_changes() -> None:
    current = (
        CurrentMembership(RESEARCH, TeamRole.VIEWER, MembershipSource.MANUAL),
        CurrentMembership(DATA, TeamRole.MEMBER, MembershipSource.MANUAL),
    )
    changes, _, _ = plan(current, ("g-research-leads",))
    assert changes == set()


def test_a_mapping_membership_leaves_when_its_group_is_gone_or_its_mapping_was_deleted() -> None:
    current = (
        CurrentMembership(WRITING, TeamRole.MEMBER, MembershipSource.MAPPING),
        CurrentMembership(DATA, TeamRole.MEMBER, MembershipSource.MAPPING),
    )
    changes, _, _ = plan(current, ("g-research",), leads={WRITING: 2, DATA: 1})
    assert changes == {
        TeamChange(RESEARCH, TeamRole.MEMBER, None),
        TeamChange(WRITING, None, TeamRole.MEMBER),
        TeamChange(DATA, None, TeamRole.MEMBER),
    }


def test_the_last_lead_is_kept_with_a_notice() -> None:
    current = (CurrentMembership(RESEARCH, TeamRole.LEAD, MembershipSource.MAPPING),)
    changes, kept, _ = plan(current, ("g-research",), leads={RESEARCH: 1})
    assert (changes, kept) == (set(), (RESEARCH,))
    changes, kept, _ = plan(current, (), leads={RESEARCH: 1})
    assert (changes, kept) == (set(), (RESEARCH,))


def test_a_lead_with_another_lead_beside_them_is_lowered_or_removed() -> None:
    current = (CurrentMembership(RESEARCH, TeamRole.LEAD, MembershipSource.MAPPING),)
    changes, kept, _ = plan(current, ("g-research",), leads={RESEARCH: 2})
    assert (changes, kept) == ({TeamChange(RESEARCH, TeamRole.MEMBER, TeamRole.LEAD)}, ())


@pytest.mark.parametrize("state", [GroupsState.OVERAGE, GroupsState.MISSING])
def test_an_overage_or_a_missing_claim_changes_nothing_and_asks_for_the_notice(state: GroupsState) -> None:
    current = (CurrentMembership(WRITING, TeamRole.MEMBER, MembershipSource.MAPPING),)
    assert plan(current, None, state=state) == (set(), (), True)


def test_a_provider_that_sends_no_groups_changes_nothing_and_asks_for_no_notice() -> None:
    current = (CurrentMembership(WRITING, TeamRole.MEMBER, MembershipSource.MAPPING),)
    assert plan(current, None, state=GroupsState.NOT_SENT) == (set(), (), False)


def test_a_mapping_never_makes_a_viewer() -> None:
    with pytest.raises(ValueError, match="viewer"):
        GroupMapping("g", RESEARCH, TeamRole.VIEWER)


# -- staged settings -------------------------------------------------------------------------------------------------

ISSUER = "https://id.acme.example"


def connection(
    client_id: str = "app-1", last4: str = "abcd", field: SecretField = SecretField.CLIENT_SECRET
) -> Connection:
    return Connection(
        settings=ProviderSettings.oidc(issuer=ISSUER, client_id=client_id),
        secret=SealedSecret(
            ciphertext=b"c", nonce=b"n" * 12, key_id="k1", last4=last4, ends_on=None, set_at=START, field=field
        ),
    )


def provider(status: ProviderStatus = ProviderStatus.OFF) -> IdentityProvider:
    return IdentityProvider(org_id=uuid.uuid4(), id=uuid.uuid4(), name="Acme sign-in", status=status, live=connection())


def passed(
    item: IdentityProvider,
    *,
    of: SettingsUnderTest = SettingsUnderTest.LIVE,
    at: dt.datetime = START,
    version: int | None = None,
) -> bool:
    return item.test_passed(
        test_id=uuid.uuid4(), of=of, tested_version=item.version if version is None else version, now=at
    )


def test_turning_on_needs_a_passed_test_of_the_live_settings_within_24_hours() -> None:
    item = provider()
    with pytest.raises(TransitionNotAllowed):
        item.turn_on(START)
    passed(item)
    with pytest.raises(TransitionNotAllowed):
        item.turn_on(START + dt.timedelta(hours=24))
    item.turn_on(START + dt.timedelta(hours=23))
    assert item.status is ProviderStatus.ON


def test_a_test_started_before_a_change_does_not_count() -> None:
    item = provider()
    started_at = item.version
    item.change(now=START, connection=connection(client_id="app-2"))
    passed(item, version=started_at)
    with pytest.raises(TransitionNotAllowed):
        item.turn_on(START)


def test_while_off_a_change_applies_at_once_and_voids_the_passed_test() -> None:
    item = provider()
    passed(item)
    outcome = item.change(now=START, connection=connection(client_id="app-2"))
    assert (outcome.staged, outcome.voided_test) == (False, True)
    assert item.live is not None
    assert item.live.settings.client_id == "app-2"
    with pytest.raises(TransitionNotAllowed):
        item.turn_on(START)


def on_provider() -> IdentityProvider:
    item = provider()
    passed(item)
    item.turn_on(START)
    return item


def test_while_on_a_connection_change_is_staged_and_sign_in_keeps_the_live_settings() -> None:
    item = on_provider()
    outcome = item.change(now=START, name="Acme Entra", connection=connection(client_id="app-2", last4="wxyz"))
    assert outcome.staged
    assert item.live is not None
    assert item.live.settings.client_id == "app-1"
    assert item.staged is not None
    assert item.staged.secret.last4 == "wxyz"
    assert item.name == "Acme Entra", "the name applies at once"


def test_a_passing_test_of_the_staged_settings_applies_them_and_asks_to_seal_the_secret_again() -> None:
    item = on_provider()
    item.change(now=START, connection=connection(client_id="app-2", field=SecretField.STAGED_CLIENT_SECRET))
    staged_at = item.staged_version
    assert staged_at is not None
    assert passed(item, of=SettingsUnderTest.STAGED, version=staged_at)
    assert item.live is not None
    assert item.live.settings.client_id == "app-2"
    assert (item.staged, item.reseal_staged_secret) == (None, True)


def test_staged_settings_that_keep_the_live_secret_apply_without_sealing_it_again() -> None:
    item = on_provider()
    assert item.live is not None
    kept = item.live.secret
    item.change(now=START, connection=Connection(ProviderSettings.oidc(issuer=ISSUER, client_id="app-2"), kept))
    staged_at = item.staged_version
    assert staged_at is not None
    assert passed(item, of=SettingsUnderTest.STAGED, version=staged_at)
    assert item.live is not None
    assert (item.live.settings.client_id, item.live.secret, item.reseal_staged_secret) == ("app-2", kept, False)


def test_a_test_of_staged_settings_that_changed_since_applies_nothing() -> None:
    item = on_provider()
    item.change(now=START, connection=connection(client_id="app-2"))
    first = item.staged_version
    item.change(now=START, connection=connection(client_id="app-3"))
    assert first is not None
    assert not passed(item, of=SettingsUnderTest.STAGED, version=first)
    assert item.live is not None
    assert item.live.settings.client_id == "app-1"


def test_turning_off_is_refused_while_required_and_removing_only_while_off() -> None:
    item = on_provider()
    with pytest.raises(TransitionNotAllowed):
        item.turn_off(required=True)
    with pytest.raises(TransitionNotAllowed):
        item.remove(START)
    item.turn_off(required=False)
    item.remove(START)
    assert (item.status, item.live, item.removed_at) == (ProviderStatus.REMOVED, None, START)
    with pytest.raises(TransitionNotAllowed):
        item.change(now=START, name="again")


def test_a_kind_cannot_change() -> None:
    item = provider()
    google = Connection(
        settings=ProviderSettings.google(domain="acme.example", client_id="app-1"), secret=connection().secret
    )
    with pytest.raises(ValidationFailed):
        item.change(now=START, connection=google)


# -- suspension ------------------------------------------------------------------------------------------------------


def times(days_ago: float, *, deployment_days_ago: float | None = None) -> ProviderIdentityTimes:
    return ProviderIdentityTimes(
        provider_last_sign_in_at=START - dt.timedelta(days=days_ago),
        provider_linked_at=START - dt.timedelta(days=60),
        deployment_last_sign_in_at=(
            START - dt.timedelta(days=deployment_days_ago) if deployment_days_ago is not None else None
        ),
    )


TURNED_ON = START - dt.timedelta(days=90)


def state(item: ProviderIdentityTimes | None, **options: object) -> Suspension:
    arguments: dict[str, object] = {
        "turned_on_at": TURNED_ON,
        "required_since": None,
        "window_days": 7,
        "service_account": False,
    }
    arguments.update(options)
    return suspension(item, now=START, **arguments)  # type: ignore[arg-type]


def suspended(item: ProviderIdentityTimes | None, **options: object) -> bool:
    return state(item, **options).suspended


def test_a_member_is_suspended_once_the_last_accepted_sign_in_is_older_than_the_window() -> None:
    assert not suspended(times(6.9))
    assert suspended(times(7))
    assert suspended(times(2), window_days=1)


def test_a_deployment_provider_sign_in_counts_while_the_provider_is_not_required() -> None:
    assert not suspended(times(10, deployment_days_ago=1))


def test_requiring_the_day_after_a_deployment_sign_in_moves_no_deadline() -> None:
    before = state(times(10, deployment_days_ago=2))
    after = state(times(10, deployment_days_ago=2), required_since=START - dt.timedelta(days=1))
    assert (before.suspended, after.suspended, after.ends_at) == (False, False, before.ends_at)


def test_a_deployment_sign_in_after_the_requirement_started_counts_only_up_to_its_start() -> None:
    item = state(times(10, deployment_days_ago=0.5), required_since=START - dt.timedelta(days=8))
    assert item.suspended
    assert item.ends_at == START - dt.timedelta(days=1)


def test_a_member_suspended_before_requiring_stays_suspended() -> None:
    assert suspended(times(20, deployment_days_ago=9))
    assert suspended(times(20, deployment_days_ago=9), required_since=START - dt.timedelta(hours=1))


def test_a_turn_on_starts_no_window_in_the_past() -> None:
    long_ago = times(40, deployment_days_ago=None)
    assert suspended(long_ago)
    fresh = state(long_ago, turned_on_at=START - dt.timedelta(days=1))
    assert (fresh.suspended, fresh.ends_at) == (False, START + dt.timedelta(days=6))


def test_the_window_does_not_apply_without_an_identity_at_the_provider_while_off_or_for_a_service_account() -> None:
    assert not suspended(None)
    assert not suspended(times(30), turned_on_at=None)
    assert not suspended(times(30), service_account=True)


def test_the_notice_is_due_from_two_days_before_and_at_once_when_less_remains() -> None:
    assert state(times(5)).notice_due
    assert not state(times(4.9)).notice_due
    assert not state(times(7)).notice_due
    assert state(times(40), turned_on_at=START - dt.timedelta(days=6)).notice_due


def test_an_identity_without_a_sign_in_counts_from_when_it_was_linked() -> None:
    linked_only = ProviderIdentityTimes(provider_last_sign_in_at=None, provider_linked_at=START - dt.timedelta(days=8))
    assert suspended(linked_only)


@pytest.mark.parametrize("days", [0, 31, True])
def test_the_window_is_one_to_thirty_days(days: int) -> None:
    with pytest.raises(ValidationFailed):
        suspended(times(1), window_days=days)


def test_a_providers_name_is_one_to_eighty_characters_once_its_white_space_is_collapsed() -> None:
    assert provider_name("  Acme \t sign-in\n") == "Acme sign-in"
    assert provider_name("A" * 80) == "A" * 80
    for refused in ("A" * 81, " \t "):
        with pytest.raises(ValidationFailed):
            provider_name(refused)
