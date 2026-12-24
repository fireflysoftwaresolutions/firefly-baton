"""postWatchEvents' rules on the watch's ports in memory and the journal's real rules (ADR 0039 decision 4, R47.2,
R47.3, D76): each observation once per device and client sequence, recorded with trust device_watch; an edit inside
another member's claim answers the conflict and its notification, records it, and tells the holder once; nothing is
claimed or blocked; and the refusals come before anything is recorded."""

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.watch.ports import WatchedFolder
from baton_server.integration.watch.service import WatchService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.principal import ProjectRole
from packages.server.tests.unit.execution.slices import device, device_caller
from packages.server.tests.unit.watch.fakes import (
    ANA,
    ANA_SESSION,
    BEN,
    BEN_SESSION,
    CLAIM,
    FOLDER,
    GIT,
    LIBRARY,
    PROJECT,
    SECOND_CLAIM,
    World,
    held_by_ana,
    observation,
)

BEN_DEVICE = device_caller("ben")


@pytest.fixture
def world() -> World:
    return World()


def service(world: World) -> WatchService:
    return WatchService(
        world.sequences, world.sources, world.conflicts, world.sessions, world.notices, world.journal, world.clock
    )


async def observe(world: World, *observations: dict[str, Any], caller: Any = BEN_DEVICE) -> dict[str, Any]:
    return (await service(world).observe(caller, {"observations": list(observations)})).wire()


async def test_a_save_is_recorded_once_with_the_member_device_hash_and_trust_device_watch(world: World) -> None:
    answer = await observe(world, observation(1))
    assert answer == {"accepted": 1, "duplicates": 0, "conflicts": [], "ignored": []}
    (entry,) = world.entries()
    assert (entry.type, entry.subject_type, entry.subject_id, entry.project_id) == (
        "watch.observed",
        "source",
        str(FOLDER),
        PROJECT,
    )
    assert entry.attribution.trust is TrustLevel.DEVICE_WATCH
    assert (entry.attribution.member_id, entry.attribution.device_id, entry.attribution.session_id) == (
        BEN,
        device("ben"),
        None,
    )
    assert entry.payload["content_hash"] == "3b18e512dba79e4c8300dd08aeb37f8e728b8dad"
    assert entry.payload["signal"] == "unattributed"
    assert entry.client.seq == 1


async def test_a_repeated_client_seq_is_answered_as_a_duplicate_and_not_recorded_again(world: World) -> None:
    await observe(world, observation(1), observation(2))
    again = await observe(world, observation(2), observation(3))
    assert (again["accepted"], again["duplicates"]) == (1, 1)
    assert [entry.client.seq for entry in world.entries()] == [1, 2, 3]


async def test_the_same_client_seq_from_another_device_is_its_own_observation(world: World) -> None:
    await observe(world, observation(1))
    other = dataclasses.replace(BEN_DEVICE, device_id=uuid.uuid5(uuid.NAMESPACE_URL, "device:ben-xps"))
    answer = await observe(world, observation(1), caller=other)
    assert (answer["accepted"], answer["duplicates"]) == (1, 0)


async def test_a_save_inside_another_members_claim_answers_the_conflict_and_records_it(world: World) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    answer = await observe(world, observation(4))
    (conflict,) = answer["conflicts"]
    assert (conflict["client_seq"], conflict["path"], conflict["conflict"]["claim"]) == (
        4,
        "pricing/eu.xlsx",
        encode("clm", CLAIM),
    )
    assert conflict["notification"] == (
        "baton: Ana Ruiz holds pricing/eu.xlsx (exclusive claim); your save is recorded, nothing was blocked."
    )
    assert world.types() == ["watch.observed", "claim.conflict_observed"]
    recorded = world.entries()[1]
    assert (recorded.subject_id, recorded.attribution.trust) == (str(CLAIM), TrustLevel.DEVICE_WATCH)
    assert recorded.payload == {
        "path": "pricing/eu.xlsx",
        "device": str(device("ben")),
        "signal": "unattributed",
        "observer_member": str(BEN),
    }


async def test_the_holder_is_told_once_per_claim_in_their_session_and_inbox(world: World) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    world.conflicts.held["pricing/de.xlsx"] = (held_by_ana(),)
    await observe(world, observation(1), observation(2), observation(3, "pricing/de.xlsx"))
    summary = "baton: Ben Ito saved pricing/eu.xlsx and 1 more inside your claim (seen by baton watch)"
    assert world.notices.sessions == [(ANA_SESSION, CLAIM, BEN, "pricing/eu.xlsx and 1 more")]  # ids (D812)
    assert world.notices.members == [(ANA, CLAIM, PROJECT, summary)]


async def test_thirty_autosaves_in_five_minutes_tell_the_holder_once_and_warn_the_editor_each_time(
    world: World,
) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    answers = []
    for seq in range(1, 31):
        answers.append(await observe(world, observation(seq)))
        world.clock.advance(seconds=10)
    assert [len(answer["conflicts"]) for answer in answers] == [1] * 30
    assert world.types().count("claim.conflict_observed") == 30
    summary = "baton: Ben Ito saved pricing/eu.xlsx inside your claim (seen by baton watch)"
    assert world.notices.sessions == [(ANA_SESSION, CLAIM, BEN, "pricing/eu.xlsx")]
    assert world.notices.members == [(ANA, CLAIM, PROJECT, summary)]


async def test_the_holder_is_told_again_only_after_ten_minutes_without_a_save_inside_the_claim(
    world: World,
) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    await observe(world, observation(1))
    world.clock.advance(minutes=9, seconds=59)
    await observe(world, observation(2))
    world.clock.advance(minutes=10)
    await observe(world, observation(3))
    assert [member for member, *_ in world.notices.members] == [ANA]
    world.clock.advance(minutes=10, seconds=1)
    await observe(world, observation(4))
    assert [member for member, *_ in world.notices.members] == [ANA, ANA]
    assert len(world.notices.sessions) == 2


async def test_each_member_saving_inside_the_claim_is_told_to_the_holder_once(world: World) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    carl = device_caller("carl")
    await observe(world, observation(1))
    for seq in (1, 2):
        world.clock.advance(seconds=30)
        await observe(world, observation(seq), caller=carl)
    assert [(member, claim) for member, claim, *_ in world.notices.members] == [(ANA, CLAIM), (ANA, CLAIM)]


async def test_a_change_that_is_not_an_edit_here_meets_no_claim(world: World) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(),)
    answer = await observe(
        world,
        observation(1, signal="sync_client"),
        observation(2, placeholder=True),
        observation(3, event="metadata_changed"),
    )
    assert (answer["accepted"], answer["conflicts"]) == (3, [])
    assert world.types() == ["watch.observed"] * 3
    assert world.notices.members == []


async def test_an_exempt_path_is_ignored_and_not_recorded(world: World) -> None:
    world.conflicts.exempt.add("build/out.pdf")
    answer = await observe(world, observation(1, "build/out.pdf"), observation(2))
    assert (answer["accepted"], answer["ignored"]) == (1, [1])
    assert [entry.payload["path"] for entry in world.entries()] == ["pricing/eu.xlsx"]


async def test_a_synced_folder_asks_for_the_document_each_edited_path_is(world: World) -> None:
    world.sources.folders[FOLDER] = WatchedFolder(PROJECT, "folder", archived=False, base_uri=LIBRARY)
    await observe(world, observation(1, "EU study/eu-study.docx"), observation(2, "notes.txt", signal="sync_client"))
    ((source, paths, documents),) = world.conflicts.asked
    assert (source, paths) == (FOLDER, ("EU study/eu-study.docx", "notes.txt"))
    assert documents == {"EU study/eu-study.docx": f"{LIBRARY}EU%20study/eu-study.docx"}


async def test_a_named_session_is_kept_only_when_it_is_live_on_this_device(world: World) -> None:
    world.sessions.live.add(BEN_SESSION)
    stranger = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000eeee")
    await observe(
        world,
        observation(1, "drafts/a.md", signal="agent_claim", session=encode("ses", BEN_SESSION)),
        observation(2, "notes/b.md", signal="agent_report", session=encode("ses", stranger)),
    )
    first, second = world.entries()
    assert (first.payload["signal"], first.payload["session"], first.attribution.session_id) == (
        "agent_claim",
        str(BEN_SESSION),
        BEN_SESSION,
    )
    assert (second.payload["signal"], "session" in second.payload, second.attribution.session_id) == (
        "unattributed",
        False,
        None,
    )


async def test_a_replayed_observation_keeps_its_client_time_and_outage(world: World) -> None:
    await observe(world, observation(9, client_time="2026-12-22T10:00:00Z", outage=True))
    (entry,) = world.entries()
    assert (entry.client.seq, entry.client.outage, entry.client.time) == (
        9,
        True,
        dt.datetime(2026, 12, 22, 10, 0, tzinfo=dt.UTC),
    )


async def test_a_rename_is_indexed_by_its_old_and_new_path(world: World) -> None:
    await observe(world, observation(1, "pricing/EU.xlsx", event="renamed", from_path="pricing/old.xlsx"))
    (entry,) = world.entries()
    assert [(path.path, path.path_key, path.role) for path in entry.paths] == [
        ("pricing/old.xlsx", "pricing/old.xlsx", "moved_from"),
        ("pricing/EU.xlsx", "pricing/eu.xlsx", "moved_to"),
    ]


async def test_two_claims_in_the_way_of_one_save_are_two_conflicts(world: World) -> None:
    world.conflicts.held["pricing/eu.xlsx"] = (held_by_ana(), held_by_ana(SECOND_CLAIM, mode="shared"))
    answer = await observe(world, observation(1))
    assert [c["conflict"]["mode"] for c in answer["conflicts"]] == ["exclusive", "shared"]
    assert world.types() == ["watch.observed", "claim.conflict_observed", "claim.conflict_observed"]


@pytest.mark.parametrize(
    "caller",
    [
        dataclasses.replace(BEN_DEVICE, token_kind=TokenKind.SESSION.value, session_id=BEN_SESSION),
        dataclasses.replace(BEN_DEVICE, token_kind=TokenKind.CONNECTOR.value, device_id=None),
    ],
)
async def test_only_the_device_token_reports_a_watch(world: World, caller: Any) -> None:
    with pytest.raises(Forbidden):
        await observe(world, observation(1), caller=caller)
    assert world.entries() == []
    assert world.sequences.rows == set()


async def test_a_git_source_is_refused_before_anything_is_recorded(world: World) -> None:
    with pytest.raises(ValidationFailed) as refused:
        await observe(world, observation(1), observation(2, source=encode("src", GIT)))
    assert refused.value.extensions["errors"][0]["pointer"] == "/observations/1/source"
    assert world.entries() == []


async def test_a_project_the_member_cannot_see_is_not_found(world: World) -> None:
    world.sources.role_of.clear()
    with pytest.raises(NotFound):
        await observe(world, observation(1))
    unknown = encode("src", uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa"))
    with pytest.raises(NotFound):
        await observe(World(), observation(1, source=unknown))


async def test_a_viewer_of_the_project_is_refused(world: World) -> None:
    world.sources.role_of[PROJECT] = ProjectRole.VIEWER
    with pytest.raises(Forbidden):
        await observe(world, observation(1))
    assert world.entries() == []


async def test_an_archived_project_is_refused_by_its_name(world: World) -> None:
    """A save in a folder of archived Legacy is refused naming Legacy, as a claim there is (R21.5)."""
    world.sources.folders[FOLDER] = WatchedFolder(PROJECT, "folder", archived=True, project_name="Legacy")
    with pytest.raises(Forbidden) as refused:
        await observe(world, observation(1))

    assert (refused.value.slug, refused.value.detail) == (
        ProblemType.ARCHIVED_PROJECT,
        "Legacy is archived: baton watch records no saves there.",
    )


async def test_the_project_of_a_source_and_path_is_read_once_per_call(world: World) -> None:
    await observe(world, observation(1), observation(2), observation(3, "pricing/de.xlsx"))
    assert world.sources.reads == 2
