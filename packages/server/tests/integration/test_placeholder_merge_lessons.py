"""A placeholder's lessons at its merge, through the whole server on PostgreSQL 17 (R32.13, R16.12).

Ana runs a devkit import that leaves six lessons by the placeholder of an identity it could not match; a person
confirms one of them in the console. Before Omar merges the placeholder into Ana, the merge preview counts the five
lessons that still wait for confirmation apart from all six; after the merge the lessons name Ana as their author, the
merge confirms none of them, and Lessons to confirm in their project (the lessons that are not shared yet) lists the
five.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.adapters.web.bodies import merge_preview_body
from baton_server.identity.application.imports import ImportIdentities
from baton_server.identity.application.people import MemberService, MergePreview
from baton_server.knowledge.application.lessons import LessonService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue = served.issue

WAITING = 5
"""The placeholder's lessons still waiting for confirmation at the merge; one more was confirmed before it."""


def in_the_console(org: Organization, member_id: uuid.UUID, *, step_up_until: dt.datetime | None = None) -> Principal:
    """A person signed in to the console; an admin with ``step_up_until`` for a privileged change."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        org_role=OrgRole.ADMIN,
        console_session_id=uuid.uuid4(),
        step_up_until=step_up_until,
    )


class Imported:
    """The organization after Ana's import: her member (the organization's own), Omar the admin who merges, the
    placeholder the import made, and the placeholder's lessons by devkit id, the first of them confirmed."""

    def __init__(self, application: Running, org: Organization, omar: Member) -> None:
        self.application, self.org, self.omar = application, org, omar
        self.placeholder = uuid.uuid4()
        self.lessons: list[str] = []

    async def unit(self, work: Callable[[], Any]) -> Any:
        return await self.application.in_unit(self.org.id, self.org.member_id, work)

    async def run_the_import(self) -> None:
        """Ana's import: the identity ``ana@old-mac`` matches nobody, so its lessons arrive by a placeholder and wait
        for confirmation (R32.13)."""
        imports, lessons = self.application.bean(ImportIdentities), self.application.bean(LessonService)
        ana = Principal(
            org_id=self.org.id,
            kind=PrincipalKind.MEMBER,
            scopes=ALL_SCOPES,
            trust=TrustLevel.DEVICE_CLI,
            surface=Surface.LOCAL,
            member_id=self.org.member_id,
            org_role=OrgRole.ADMIN,
        )
        resolved = await self.unit(lambda: imports.resolve(ana, ["ana@old-mac"], {}))
        self.placeholder = resolved["ana@old-mac"].member_id
        for n in range(WAITING + 1):
            human_id = f"L-i1jk00merge{n}"
            await self.unit(lambda human_id=human_id: lessons.import_lesson(ana, **self._lesson(human_id)))
            self.lessons.append(human_id)

    def _lesson(self, human_id: str) -> dict[str, Any]:
        return {
            "human_id": human_id,
            "author_member_id": self.placeholder,
            "agent_authored": False,
            "scope_kind": "project",
            "project_id": self.org.project_id,
            "initiative_id": None,
            "title": f"Cite the source of every market figure ({human_id})",
            "kind": "mistake",
            "severity": "medium",
            "status": "open",
            "archived": False,
            "occurrences": 1,
            "prevention": "rule",
            "prevention_ref": None,
            "sections": {"What happened": "A market size went out without its source."},
            "anchors": {"activities": ["research"]},
            "first_seen": dt.date(2026, 11, 2),
            "last_seen": dt.date(2026, 11, 9),
            "original_time": dt.datetime(2026, 11, 9, 8, 30, tzinfo=dt.UTC),
            "original_member": None,
        }

    async def confirm_the_first(self) -> None:
        """Omar confirms one of the placeholder's lessons in the console before anyone merges it."""
        lessons = self.application.bean(LessonService)
        omar = in_the_console(self.org, self.omar.member_id)
        await self.unit(lambda: lessons.confirm_lesson(omar, self.lessons[0], based_on=1))

    async def preview(self) -> MergePreview:
        members = self.application.bean(MemberService)
        omar = in_the_console(self.org, self.omar.member_id)
        return await self.unit(lambda: members.preview_merge(omar, self.placeholder, self.org.member_id))

    async def merge(self) -> None:
        """Omar, signed in a moment ago, merges the placeholder into Ana (``mergeMember``)."""
        members, clock = self.application.bean(MemberService), self.application.bean(DatabaseClock)

        async def merged() -> None:
            omar = in_the_console(
                self.org, self.omar.member_id, step_up_until=await clock.now() + dt.timedelta(minutes=15)
            )
            await members.merge(
                omar, self.placeholder, into_id=self.org.member_id, reason="The same person, new laptop."
            )

        await self.unit(merged)


async def imported(application: Running, org: Organization, baton: Any) -> Imported:
    omar = await add_member(baton, org, "Omar")
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", org.id, omar.member_id
        )
    world = Imported(application, org, omar)
    await world.run_the_import()
    await world.confirm_the_first()
    return world


async def test_the_merge_preview_counts_the_lessons_still_waiting_for_confirmation_apart_from_all_of_them(
    application: Running, organization: Organization, baton: Any
) -> None:
    """AC-198: the merge dialog's "5 lessons still wait for confirmation" comes from this count."""
    world = await imported(application, organization, baton)

    preview = await world.preview()

    assert (preview.counts.lessons, preview.counts.lessons_unconfirmed) == (WAITING + 1, WAITING)
    counts = merge_preview_body(preview)["counts"]
    assert (counts["lessons"], counts["lessons_unconfirmed"]) == (WAITING + 1, WAITING)


async def test_the_merge_names_the_member_as_author_and_its_lessons_still_wait_in_lessons_to_confirm(
    application: Running, organization: Organization, baton: Any, issue: Callable[..., Any]
) -> None:
    """AC-198: the lessons, and the texts each holds, name Ana from the merge on; none of them is confirmed by it."""
    world = await imported(application, organization, baton)

    await world.merge()

    token = await issue(organization)
    query = {"project": encode("prj", organization.project_id), "shared": "false", "limit": "50"}
    async with http(token) as client:
        answer = await client.get(f"{application.url}/v1/lessons", params=query)
    assert answer.status_code == 200, answer.text
    to_confirm = answer.json()["items"]
    ana = encode("mbr", organization.member_id)
    assert sorted(lesson["id"] for lesson in to_confirm) == world.lessons[1:]
    assert {(lesson["recorded_by"], lesson["confirmed_at"]) for lesson in to_confirm} == {(ana, None)}
    assert {(lesson["happened"]["author"]["id"], lesson["happened"]["author"]["former"]) for lesson in to_confirm} == {
        (ana, False)
    }
    assert {lesson["happened"]["framed"].split(",", 1)[0] for lesson in to_confirm} == {"[baton: text by Ana"}
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT human_id, recorded_by_member_id, confirmed_at IS NOT NULL AS confirmed FROM lessons "
            "WHERE org_id = $1 AND human_id = ANY($2::text[]) ORDER BY human_id",
            organization.id,
            world.lessons,
        )
    assert [(row["human_id"], row["recorded_by_member_id"], row["confirmed"]) for row in rows] == [
        (human_id, organization.member_id, human_id == world.lessons[0]) for human_id in world.lessons
    ]


async def test_the_merge_is_journaled_naming_omar_and_his_reason(
    application: Running, organization: Organization, baton: Any, issue: Callable[..., Any]
) -> None:
    """AC-189 (R16.12), with the dialog's words of members-model.spec.ts, the stale sign-in refused and the second
    merge refused of test_identity_access.py, and the lessons above: the journal names Omar and his reason."""
    world = await imported(application, organization, baton)

    await world.merge()

    async with http(await issue(organization, scopes=frozenset({Scope.JOURNAL_READ}))) as client:
        answer = await client.get(f"{application.url}/v1/journal/entries", params={"type": "member.merged"})
    assert answer.status_code == 200, answer.text
    [entry] = [e for e in answer.json()["items"] if e["subject"]["id"] == encode("mbr", world.placeholder)]
    assert entry["attribution"]["member"]["id"] == encode("mbr", world.omar.member_id)
    assert [(text["field"], text["text"]["text"]) for text in entry["texts"]] == [
        ("reason", "The same person, new laptop.")
    ]
