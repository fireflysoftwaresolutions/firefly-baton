"""``GET /v1/projects/{projectId}/claims-map`` over HTTP (getClaimsMap, OQ-8, ADR 0046): the live claims of a source
and the paths its project's journal names in the last 30 days, as one tree in path order, paged, with who touched
a path in the last day; now or as of a past moment. Every answer validates against contracts/openapi.yaml."""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.coordination.adapters.web.controller import ClaimController
from baton_server.coordination.application.claims import ClaimService
from baton_server.coordination.application.claims_map import ClaimsMap
from baton_server.coordination.application.handlers import (
    GetClaimHandler,
    GetClaimQueueHandler,
    GetClaimsMapHandler,
    ListClaimsHandler,
    ReleaseClaimHandler,
    RequestClaimHandler,
)
from baton_server.coordination.application.ports import (
    ClaimHistory,
    ClaimReader,
    Items,
    Projects,
    SourceInfo,
    TouchedPaths,
)
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.claims_map import TouchedPath
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE, START, path_claim, session
from packages.server.tests.unit.coordination.fakes import MemoryClaimHistory, MemoryItems, MemoryPositions
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World, principal
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

BEANS = (
    ClaimController,
    RequestClaimHandler,
    ReleaseClaimHandler,
    GetClaimHandler,
    GetClaimQueueHandler,
    ListClaimsHandler,
    GetClaimsMapHandler,
    ClaimsMap,
)
LEA = uuid.uuid5(uuid.NAMESPACE_URL, "member:lea")
OUTSIDER = principal("rui")
OTHER_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
MAP = f"/v1/projects/{encode('prj', PROJECT)}/claims-map"


@dataclass(frozen=True)
class Edit:
    path: str
    at: dt.datetime
    by: Attribution
    project_id: uuid.UUID = PROJECT
    source_id: uuid.UUID = SOURCE


@dataclass
class Journaled(TouchedPaths):
    """``TouchedPaths`` over recorded edits, grouped and cut as the SQL read groups them."""

    edits: list[Edit] = field(default_factory=list[Edit])

    async def touched(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        *,
        under_key: str,
        levels: int,
        since: dt.datetime,
        until: dt.datetime | None,
        recent_since: dt.datetime,
        limit: int,
        after_key: str | None = None,
    ) -> list[TouchedPath]:
        root = tuple(under_key.split("/")) if under_key else ()
        after = tuple(after_key.split("/")) if after_key else None
        groups: dict[tuple[str, ...], list[tuple[Edit, tuple[str, ...]]]] = {}
        for edit in self.edits:
            key = tuple(edit.path.lower().split("/"))
            if (edit.project_id, edit.source_id) != (project_id, source_id) or key[: len(root)] != root:
                continue
            if not since < edit.at <= (until or edit.at):
                continue
            groups.setdefault(key[: len(root) + levels], []).append((edit, key))
        rows: list[TouchedPath] = []
        for key, members in sorted(groups.items()):
            if after is not None and key <= after:
                continue
            latest = max(members, key=lambda member: member[0].at)[0]
            recent = [edit for edit, _ in members if edit.at > recent_since]
            last_recent = max(recent, key=lambda edit: edit.at) if recent else None
            rows.append(
                TouchedPath(
                    key="/".join(key),
                    path="/".join(latest.path.split("/")[: len(key)]),
                    last_at=latest.at,
                    deeper=any(len(full) > len(key) for _, full in members),
                    recent_at=last_recent.at if last_recent else None,
                    recent_by=last_recent.by if last_recent else None,
                )
            )
        return rows[:limit]


@dataclass
class Web:
    client: PyFlyTestClient
    world: World
    journaled: Journaled
    history: MemoryClaimHistory


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    world = World()
    references = FakeReferences()
    for who, name in ((ANA, "Ana"), (BEN, "Ben")):
        assert who.member_id is not None
        references.person(who.member_id, name)
    references.person(LEA, "Lea")
    world.store.hidden_projects.add(OTHER_PROJECT)
    items = MemoryItems()
    history = MemoryClaimHistory(world.store)
    journaled = Journaled()
    overrides = {
        ClaimService: world.service,
        ClaimViews: ClaimViews(references, world.store, items, world.clock, history, projects=world.store),
        ClaimReader: world.store,
        ClaimHistory: history,
        Projects: world.store,
        Items: items,
        References: references,
        TouchedPaths: journaled,
        DatabaseClock: world.clock,
        StateReads: StateReads(Journal(world.journal_store, world.clock, positions=MemoryPositions())),
    }
    callers = {"ana": ANA, "ben": BEN, "rui": OUTSIDER}
    async with web_client(*BEANS, callers=callers, overrides=overrides) as client:
        yield Web(client, world, journaled, history)


def claim(web: Web, who: str, *patterns: str, wait: bool = False) -> dict[str, Any]:
    resource = {"kind": "path", "source": encode("src", SOURCE), "patterns": list(patterns)}
    body = {"resource": resource, "mode": "exclusive", "wait": wait}
    return answer(web.client.post("/v1/claims", json=body, headers=bearer(who)), "createClaim", 200)


def by(member: uuid.UUID) -> Attribution:
    return Attribution(ORG, TrustLevel.DEVICE_HOOK, member_id=member)


def edit(web: Web, path: str, minutes_ago: float, member: uuid.UUID = LEA, **extra: object) -> None:
    web.journaled.edits.append(Edit(path, START - dt.timedelta(minutes=minutes_ago), by(member), **extra))  # type: ignore[arg-type]


def nodes(body: dict[str, object]) -> list[tuple[str, str, int]]:
    return [(node["path"], node["kind"], node["children"]) for node in body["nodes"]]  # type: ignore[index, union-attr]


async def test_the_map_shows_claims_and_journaled_paths_of_the_last_30_days_with_their_holders(web: Web) -> None:
    held = claim(web, "ben", "src/api/**")
    waiting = claim(web, "ana", "src/api/users.py", wait=True)
    edit(web, "src/api/users.py", 5)
    edit(web, "docs/old-notes.md", 31 * 24 * 60)

    response = web.client.get(MAP, headers=bearer("ana"))
    body = answer(response, "getClaimsMap", 200)

    assert (body["project"], body["source"], body["root"]) == (encode("prj", PROJECT), encode("src", SOURCE), "")
    assert body["built_from"] == "claims and journaled paths of the last 30 days"
    assert nodes(body) == [("src", "dir", 1), ("src/api", "dir", 1), ("src/api/users.py", "file", 0)]
    api, users = body["nodes"][1], body["nodes"][2]
    assert [(c["claim"], c["holder"]["member"]["display_name"], c["queue_length"]) for c in api["claims"]] == [
        (held["claim"]["id"], "Ben", 1)
    ]
    assert [c["claim"] for c in users["claims"]] == [waiting["claim"]["id"]]
    assert users["recently_touched_at"] == "2026-12-21T09:55:00.000000Z"
    assert users["recently_touched_by"]["member"]["display_name"] == "Lea"
    assert response.headers["baton-journal-position"] == "9"
    assert body["next_cursor"] is None


async def test_twelve_claims_and_300_journaled_paths_make_the_whole_tree_with_each_claims_holder_mode_lease_and_queue(
    web: Web,
) -> None:
    """AC-74: In use needs no file list (with the console's In use spec of the rows)."""
    held = [claim(web, "ben" if n % 2 else "ana", f"src/module{n:02d}/**")["claim"]["id"] for n in range(11)]
    waiting = claim(web, "ana", "src/module01/file001.py", wait=True)["claim"]["id"]
    touched = {f"src/module{n % 12:02d}/file{n:03d}.py" for n in range(300)}
    for path in sorted(touched):
        edit(web, path, 5)

    found: list[dict[str, Any]] = []
    cursor: str | None = ""
    while cursor is not None:
        page = answer(
            web.client.get(f"{MAP}?cursor={cursor}" if cursor else MAP, headers=bearer("ana")), "getClaimsMap"
        )
        found.extend(page["nodes"])
        cursor = page["next_cursor"]

    assert {node["path"] for node in found if node["kind"] == "file"} == touched
    claims = {c["claim"]: (node["path"], c) for node in found for c in node["claims"]}
    assert sorted(claims) == sorted([*held, waiting])
    shown = {
        path: (c["holder"]["member"]["display_name"], c["mode"], c["lease_end"]["at"], c["queue_length"])
        for path, c in claims.values()
    }
    assert shown["src/module00"] == ("Ana", "exclusive", "2026-12-21T10:10:00.000000Z", 0)
    assert shown["src/module01"] == ("Ben", "exclusive", "2026-12-21T10:10:00.000000Z", 1)
    assert [path for path, (_, mode, _, _) in shown.items() if mode != "exclusive"] == []


async def test_who_touched_a_path_comes_from_the_last_day_only(web: Web) -> None:
    edit(web, "notes/plan.md", 25 * 60)
    (node,) = [
        n for n in answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap")["nodes"] if "." in n["path"]
    ]
    assert node["recently_touched_at"] == "2026-12-20T09:00:00.000000Z"
    assert node["recently_touched_by"] is None


async def test_paths_journaled_in_another_project_of_the_same_source_are_not_shown(web: Web) -> None:
    edit(web, "src/secret/plan.md", 3, project_id=OTHER_PROJECT)
    edit(web, "src/public.md", 4)
    body = answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap")
    assert [node["path"] for node in body["nodes"]] == ["src", "src/public.md"]


async def test_under_and_depth_choose_the_subtree_and_the_deepest_nodes_count_what_lies_below(web: Web) -> None:
    claim(web, "ben", "src/api/v2/routes.py")
    edit(web, "src/api/users.py", 2)
    edit(web, "src/lib/util.py", 3)
    body = answer(web.client.get(MAP, params={"under": "src", "depth": 1}, headers=bearer("ana")), "getClaimsMap")
    assert body["root"] == "src"
    assert nodes(body) == [("src/api", "dir", 2), ("src/lib", "dir", 1)]


async def test_pages_follow_path_order_and_the_cursor_starts_right_after_the_last_node(web: Web) -> None:
    for name in ("a", "b", "c"):
        edit(web, f"{name}/notes.md", 1)
    first = answer(web.client.get(MAP, params={"limit": 4}, headers=bearer("ana")), "getClaimsMap")
    assert [node["path"] for node in first["nodes"]] == ["a", "a/notes.md", "b", "b/notes.md"]
    params = {"limit": 4, "cursor": first["next_cursor"]}
    second = answer(web.client.get(MAP, params=params, headers=bearer("ana")), "getClaimsMap")
    assert [node["path"] for node in second["nodes"]] == ["c", "c/notes.md"]
    assert second["next_cursor"] is None


async def test_as_of_shows_the_claims_and_edits_as_they_stood_then(web: Web) -> None:
    held = claim(web, "ben", "src/api/**")
    web.history.record(3)
    token = held["claim"]["fencing_token"]
    released = web.client.post(
        f"/v1/claims/{held['claim']['id']}:release", json={"fencing_token": token}, headers=bearer("ben")
    )
    answer(released, "releaseClaim", 200)
    web.history.record(5)
    edit(web, "src/api/users.py", -4)  # 10:04: after position 3 committed (10:03)

    now = answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap")
    assert all(not node["claims"] for node in now["nodes"])
    response = web.client.get(MAP, params={"as_of": "3"}, headers=bearer("ana"))
    past = answer(response, "getClaimsMap", 200)
    assert nodes(past) == [("src", "dir", 1), ("src/api", "dir", 0)]
    assert [c["claim"] for c in past["nodes"][1]["claims"]] == [held["claim"]["id"]]
    assert response.headers["baton-as-of"] == "2026-12-21T10:03:00.000000Z"
    assert response.headers["baton-journal-position"] == "3"


async def test_a_claim_read_as_of_before_it_existed_answers_404_with_the_moment(web: Web) -> None:
    web.history.record(2)
    held = claim(web, "ben", "docs/**")
    problem = answer(
        web.client.get(f"/v1/claims/{held['claim']['id']}", params={"as_of": "2"}, headers=bearer("ben")),
        "getClaim",
        404,
    )
    assert problem["did_not_exist_as_of"] == "2026-12-21T10:02:00.000000Z"


async def test_a_source_of_another_project_and_an_invisible_project_answer_404(web: Web) -> None:
    foreign = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f0f0")
    web.world.store.sources[foreign] = SourceInfo(foreign, "git", frozenset({OTHER_PROJECT}))
    answer(web.client.get(MAP, params={"source": encode("src", foreign)}, headers=bearer("ana")), "getClaimsMap", 404)
    hidden = f"/v1/projects/{encode('prj', OTHER_PROJECT)}/claims-map"
    answer(web.client.get(hidden, headers=bearer("ana")), "getClaimsMap", 404)


async def test_a_project_without_a_default_source_needs_the_source_named(web: Web) -> None:
    second = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0c5")
    web.world.store.sources[second] = SourceInfo(second, "documents", frozenset({PROJECT}))
    problem = answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap", 422)
    assert problem["errors"][0]["pointer"] == "/query/source"


@pytest.mark.parametrize("under", ["../etc", "src//api", "/src"])
async def test_an_under_that_is_not_a_wire_path_answers_422(web: Web, under: str) -> None:
    problem = answer(web.client.get(MAP, params={"under": under}, headers=bearer("ana")), "getClaimsMap", 422)
    assert problem["slug"] == "invalid-path"


# What a reader of one project learns of another project bound to the same source (D185, ADR 0036 rule 5)


def foreign(web: Web, *patterns: str, state: ClaimState) -> uuid.UUID:
    """A claim of another project on the same source, which the reader cannot see."""
    other = path_claim(session("zoe"), *patterns, state=state)
    other.project_id = OTHER_PROJECT
    web.world.store.rows[other.id] = other
    return other.id


async def test_a_granted_claim_of_another_project_is_not_on_the_map(web: Web) -> None:
    foreign(web, "src/secret/**", state=ClaimState.GRANTED)
    body = answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap")
    assert [node["path"] for node in body["nodes"]] == []


async def test_queue_lengths_count_only_the_waiters_the_reader_can_see(web: Web) -> None:
    held = claim(web, "ben", "src/api/**")
    claim(web, "ana", "src/api/users.py", wait=True)
    foreign(web, "src/api/users.py", state=ClaimState.WAITING)
    body = answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap")
    api = next(node for node in body["nodes"] if node["path"] == "src/api")
    assert [c["queue_length"] for c in api["claims"]] == [1]
    read = answer(web.client.get(f"/v1/claims/{held['claim']['id']}", headers=bearer("ana")), "getClaim")
    assert read["queue_length"] == 1


async def test_the_claim_queue_does_not_list_another_projects_waiters(web: Web) -> None:
    held = claim(web, "ben", "src/api/**")
    waiting = claim(web, "ana", "src/api/users.py", wait=True)
    hidden = foreign(web, "src/api/users.py", state=ClaimState.WAITING)
    url = f"/v1/claims/{held['claim']['id']}/queue"
    body = answer(web.client.get(url, headers=bearer("ana")), "getClaimQueue")
    listed = [item["id"] for item in (body["items"] if isinstance(body, dict) else body)]
    assert listed == [waiting["claim"]["id"]]
    assert encode("clm", hidden) not in listed


async def test_a_past_read_more_than_a_day_old_does_not_name_who_else_touched_a_path(web: Web) -> None:
    """D51 and ADR 0036 rule 5: others' activity that ended more than 24 hours before the read needs an admin or
    auditor with a reason, which this read does not take, so it names only the reader's own touches."""
    web.history.record(3)
    edit(web, "notes/plan.md", 5)  # Lea, at 09:55 on the first day
    edit(web, "notes/mine.md", 4, member=ANA.member_id)  # type: ignore[arg-type]
    web.world.clock.advance(days=3)
    past = answer(web.client.get(MAP, params={"as_of": "3"}, headers=bearer("ana")), "getClaimsMap")
    touched = {n["path"]: n["recently_touched_by"] for n in past["nodes"] if "." in n["path"]}
    assert touched["notes/plan.md"] is None
    assert touched["notes/mine.md"]["member"]["display_name"] == "Ana"


async def test_a_past_read_within_a_day_still_names_who_touched_a_path(web: Web) -> None:
    web.history.record(3)
    edit(web, "notes/plan.md", 5)
    web.world.clock.advance(hours=2)
    past = answer(web.client.get(MAP, params={"as_of": "3"}, headers=bearer("ana")), "getClaimsMap")
    (node,) = [n for n in past["nodes"] if n["path"] == "notes/plan.md"]
    assert node["recently_touched_by"]["member"]["display_name"] == "Lea"


async def test_under_a_root_the_claims_over_it_are_its_root_claims(web: Web) -> None:
    over = claim(web, "ben", "src/**")
    edit(web, "src/api/users.py", 3)
    foreign(web, "**", state=ClaimState.GRANTED)
    body = answer(web.client.get(MAP, params={"under": "src/api"}, headers=bearer("ana")), "getClaimsMap")
    assert [(c["claim"], c["holder"]["member"]["display_name"]) for c in body["root_claims"]] == [
        (over["claim"]["id"], "Ben")
    ]
    assert [node["path"] for node in body["nodes"]] == ["src/api/users.py"]
    whole = answer(web.client.get(MAP, headers=bearer("ana")), "getClaimsMap")
    assert whole["root_claims"] == []


async def test_the_map_pages_past_the_first_5000_touched_folders(web: Web) -> None:
    for number in range(5001):
        edit(web, f"interviews/{number:05d}/notes.md", 3)
    seen: list[str] = []
    params: dict[str, object] = {"under": "interviews", "depth": 1, "limit": 500}
    while True:
        body = answer(web.client.get(MAP, params=params, headers=bearer("ana")), "getClaimsMap")
        seen.extend(node["path"] for node in body["nodes"])
        if body["next_cursor"] is None:
            break
        params["cursor"] = body["next_cursor"]
    assert (len(seen), seen[-1]) == (5001, "interviews/05000")
