# ruff: noqa: F811 - the fixtures of test_sign_in_settings, imported by name
"""The admins' once-a-day sign-in notice, kept in PostgreSQL 17 (``sign_in_notices_sent``, revision 0053, D460,
AC-395).

- two server instances, each with its own in-process rate limiter, record the same refusal (an identity with a
  member's email, the same provider, the same day): the admins are told once;
- a mark is added once per kind, member, provider and day, and the hourly job forgets the days before yesterday;
- a refusal whose provider is gone by the time it is recorded keeps its ``sign_in.refused`` entry: the member,
  organization and provider are read before the day's mark, whose foreign keys would otherwise fail the unit.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.persistence.sign_in_notices import SqlSignInNoticeMarks
from baton_server.identity.application.limits import BucketRateLimiter
from baton_server.identity.application.org_sign_in import NoticeKind, ProviderSignIn, SignInRefused
from baton_server.identity.domain.providers import RefusalReason
from baton_server.identity.domain.teams import TeamRole
from packages.server.tests.integration.test_sign_in_settings import (  # noqa: F401 - the fixtures
    World,
    context,
    now,
    on_provider,
    unit,
    world,
)
from packages.server.tests.integration.test_sign_in_through_provider import (
    Notices,
    WorkSessions,
    attempt_for,
    claims_for,
    map_group,
    refused,
    signs,
)
from packages.server.tests.integration.units import in_unit


def instance(world: World, notices: Notices) -> ProviderSignIn:
    """One server instance: its own rate limiter (the process's), the notice marks in the shared database."""
    service = signs(world, notices, WorkSessions())
    service._limiter = BucketRateLimiter()
    service._notice_marks = SqlSignInNoticeMarks()
    return service


async def test_two_server_instances_tell_the_admins_once_a_day(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    _, provider_id = await on_provider(baton, world, organization)
    await map_group(organization, provider_id, "research", organization.team_id, TeamRole.MEMBER)
    issuer = f"https://login.{organization.slug}.test"
    told_by_first, told_by_second = Notices(), Notices()
    first, second = instance(world, told_by_first), instance(world, told_by_second)
    email = f"ana@{organization.slug}.test"

    for service in (first, second, first):
        attempt = attempt_for(organization, provider_id, await now(organization))
        claims = await claims_for(organization, attempt, issuer, email=email, sub=f"stranger-{attempt.record_id}")
        refusal = await refused(service, organization, attempt, claims)
        assert refusal.reason is RefusalReason.EMAIL_OF_MEMBER

    assert len(told_by_first.told) + len(told_by_second.told) == 1
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        marks = await connection.fetch(
            "SELECT kind, member_id, provider_id FROM baton.sign_in_notices_sent WHERE org_id = $1", organization.id
        )
    assert [(row["kind"], row["member_id"], row["provider_id"]) for row in marks] == [
        ("email_of_member", organization.member_id, provider_id)
    ]


async def test_a_mark_is_added_once_per_day_and_the_days_before_yesterday_are_forgotten(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    _, provider_id = await on_provider(baton, world, organization)
    marks = SqlSignInNoticeMarks()
    today = (await now(organization)).astimezone(dt.UTC).date()

    def mark(kind: NoticeKind, day: dt.date) -> Any:
        return in_unit(
            unit(organization),
            lambda: marks.first_today(
                organization.id, kind=kind, member_id=organization.member_id, provider_id=provider_id, day=day
            ),
        )

    added = [
        await mark(NoticeKind.EMAIL_OF_MEMBER, today),
        await mark(NoticeKind.EMAIL_OF_MEMBER, today),
        await mark(NoticeKind.GROUPS_UNREAD, today),
        await mark(NoticeKind.EMAIL_OF_MEMBER, today - dt.timedelta(days=1)),
        await mark(NoticeKind.EMAIL_OF_MEMBER, today - dt.timedelta(days=2)),
    ]
    forgotten = await in_unit(
        unit(organization), lambda: marks.forget_before(organization.id, day=today - dt.timedelta(days=1))
    )

    assert added == [True, False, True, True, True]
    assert forgotten == 1
    assert await mark(NoticeKind.EMAIL_OF_MEMBER, today - dt.timedelta(days=1)) is False


async def test_a_refusal_whose_provider_is_gone_keeps_its_entry_and_marks_nothing(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    told = Notices()
    service = instance(world, told)
    attempt = attempt_for(organization, uuid.uuid4(), await now(organization))  # a provider removed meanwhile
    refusal = SignInRefused(
        "Ask an admin of this organization for a link.",
        slug=ProblemType.LINK_REQUIRED,
        reason=RefusalReason.EMAIL_OF_MEMBER,
        member_id=organization.member_id,
    )

    await in_unit(unit(organization), lambda: service.record_refusal(attempt, refusal, organization.id))

    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        entries = await connection.fetch(
            "SELECT payload::text AS payload FROM baton.journal_entries WHERE org_id = $1 AND type = 'sign_in.refused'",
            organization.id,
        )
        marks = await connection.fetchval(
            "SELECT count(*) FROM baton.sign_in_notices_sent WHERE org_id = $1", organization.id
        )
    assert [json.loads(row["payload"])["attempt"] for row in entries] == [str(attempt.record_id)]
    assert (marks, told.told) == (0, [])
