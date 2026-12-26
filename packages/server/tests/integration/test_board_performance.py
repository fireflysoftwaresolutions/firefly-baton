"""A large board opens in under 1 second (AC-512, R57.12, NFR-17), against the whole server on PostgreSQL 17.

The data set: a plan's board of 1,000 open cards, 400 of them in Ready, the rest in the backlog, in progress, blocked
and in review, and 100 done in the last 14 days; 20 people and a team are responsible for them. With ``BATON_PERF=1``
the organization also holds NFR-6's volume beside the plan: 59 more projects and 199,000 more work items, 70 % of
them closed.

- An opening shows the first 50 cards of each column with each column's count, and Ready's next cards arrive only
  when a reader asks for them (``listBoardCards`` from the cell's ``next_cursor``). This runs in every suite.
- Lea opens the board 100 times, as the console's work page asks for it: at least 95 openings answer in under
  1 second, timed by the client over loopback. Times depend on the host, so this runs only with ``BATON_PERF=1``,
  on a quiet machine, as the claims' budgets do (``test_claims_performance.py``).
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import pytest_asyncio

from baton_protocol.ids import encode
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.mcp.conftest import AGENT_SCOPES, Running, application, port  # noqa: F401 - fixtures

pytestmark = pytest.mark.asyncio(loop_scope="module")

PERF = os.environ.get("BATON_PERF") == "1"
OPEN = {"backlog": 150, "ready": 400, "in_progress": 200, "blocked": 100, "in_review": 150}
DONE = 100
BACKGROUND = 199_000 if PERF else 0
PER_COLUMN = 50
OPENINGS = 100
WARM = 5
BOUND_MS = 1_000.0
VIEW = {"by": "none", "columns": "canceled"}
"""The console's work page's board read: lanes none, canceled hidden, the default 50 cards per cell."""

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  owner uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  project uuid := (SELECT id FROM baton.projects WHERE org_id = o ORDER BY id LIMIT 1);
  team uuid := (SELECT id FROM baton.teams WHERE org_id = o ORDER BY id LIMIT 1);
  plan uuid := (SELECT id FROM baton.plans WHERE org_id = o AND human_id = '{plan}');
  people uuid[];
BEGIN
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name)
  SELECT o, gen_random_uuid(), 'person', 'active', 'member', 'Person ' || g FROM generate_series(1, 19) g;
  people := ARRAY(SELECT id FROM baton.members WHERE org_id = o ORDER BY id);
  -- The plan's cards, column by column: each column's cards in one range of g, ranked as they are inserted.
  INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, priority, assignee_member_id,
                                assignee_team_id, plan_id, closed_at)
  SELECT o, gen_random_uuid(), 'T-' || lpad(g::text, 12, '0'), 'task', project, 'Card ' || g,
         CASE WHEN g <= {backlog} THEN 'backlog'
              WHEN g <= {backlog} + {ready} THEN 'ready'
              WHEN g <= {backlog} + {ready} + {in_progress} THEN 'in_progress'
              WHEN g <= {backlog} + {ready} + {in_progress} + {blocked} THEN 'blocked'
              WHEN g <= {open} THEN 'in_review'
              ELSE 'done' END,
         (ARRAY['high', 'normal', 'normal', 'low'])[1 + g % 4],
         CASE WHEN g % 7 <> 0 THEN people[1 + g % 20] END,
         CASE WHEN g % 7 = 0 THEN team END,
         plan,
         CASE WHEN g > {open} THEN now() - make_interval(days => g % 10) END
    FROM generate_series(1, {open} + {done}) g;
  INSERT INTO baton.projects (org_id, id, key, name, team_id)
  SELECT o, gen_random_uuid(), 'seed-' || left(replace(o::text, '-', ''), 8) || '/p' || g, 'Project ' || g, team
    FROM generate_series(1, 59) g;
END $seed$;
"""

BACKGROUND_BATCH = 25_000
BACKGROUND_ITEMS = r"""
INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, priority, assignee_member_id,
                              closed_at)
SELECT p.org_id, gen_random_uuid(), 'T-' || lpad((1000000 + g)::text, 12, '0'), 'task', p.projects[1 + g % 59],
       'Item ' || g,
       CASE WHEN g % 10 < 7 THEN 'done'
            ELSE (ARRAY['backlog', 'ready', 'in_progress', 'blocked', 'in_review'])[1 + g % 5] END,
       (ARRAY['high', 'normal', 'low'])[1 + g % 3], p.people[1 + g % 20],
       CASE WHEN g % 10 < 7 THEN now() - make_interval(days => g % 400) END
  FROM (SELECT $1::uuid AS org_id,
               ARRAY(SELECT id FROM baton.projects WHERE org_id = $1 AND key LIKE 'seed-%' ORDER BY id) AS projects,
               ARRAY(SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id) AS people) p
 CROSS JOIN generate_series($2::int, $3::int) g
"""
"""A batch of the other projects' items, one transaction each, so each ends within the role's statement timeout."""


@dataclass(frozen=True)
class Board:
    url: str
    token: str
    plan: str

    @property
    def query(self) -> dict[str, str]:
        return {"plan_board": self.plan, **VIEW}


async def device_token(running: Running, org: Organization) -> str:
    """A device token of the organization's first member, Lea, who may see the plan's project."""
    secret = generate_token(TokenKind.DEVICE)
    store = running.bean(TokenStore)
    clock = running.bean(DatabaseClock)

    async def add() -> None:
        token = new_token(
            org_id=org.id,
            token_id=uuid7(),
            secret=secret,
            scopes=AGENT_SCOPES,
            now=await clock.now(),
            subject_member_id=org.member_id,
            device_id=org.device_id,
        )
        await store.add(token)

    await running.in_unit(org.id, org.member_id, add)
    return secret.plaintext


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def board(baton: Any, application: Running) -> AsyncIterator[Board]:  # noqa: F811 - the MCP suite's fixture
    org = await create_organization(baton)
    registry = application.bean(RegistryApi)
    await application.in_unit(org.id, None, lambda: registry.load_built_ins(org.id))
    token = await device_token(application, org)
    async with client_with(application.url, token) as client:  # the plan as Lea creates one, with its first revision
        created = await client.post(
            "/v1/plans",
            json={"kind": "plan", "title": "EU fee launch", "project": encode("prj", org.project_id)},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert created.status_code == 201, created.text
    plan = str(created.json()["id"])
    seed = SEED.format(plan=plan, open=sum(OPEN.values()), done=DONE, **OPEN)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(seed, timeout=900)
    for start in range(1, BACKGROUND + 1, BACKGROUND_BATCH):
        async with baton.transaction("baton_app", org.id) as connection:
            end = min(start + BACKGROUND_BATCH - 1, BACKGROUND)
            await connection.execute(BACKGROUND_ITEMS, org.id, start, end, timeout=900)
    async with baton.connect() as connection:
        await connection.execute("VACUUM ANALYZE baton.work_items", timeout=900)
    yield Board(application.url, token, plan)


def client_with(url: str, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=120)


def client_of(board: Board) -> httpx.AsyncClient:
    return client_with(board.url, board.token)


async def test_a_board_of_1000_open_cards_shows_50_per_column_and_more_of_ready_only_when_asked(board: Board) -> None:
    """AC-512 (R57.12): an opening of the 1,000-card board shows each column's first 50 cards and its count; Ready's
    next 50 cards arrive only on a request for them."""
    async with client_of(board) as client:
        opened = await client.get("/v1/board", params=board.query)
        assert opened.status_code == 200, opened.text
        body = opened.json()
        [lane] = body["lanes"]
        cells = {cell["state"]: cell for cell in lane["cells"]}
        asked = await client.get(
            "/v1/board/cards",
            params={**board.query, "lane": lane["key"], "state": "ready", "cursor": cells["ready"]["next_cursor"]},
        )
        assert asked.status_code == 200, asked.text
    page = asked.json()
    first = [card["id"] for card in cells["ready"]["cards"]]
    following = [card["id"] for card in page["items"]]

    assert {column["state"]: column["count"] for column in body["columns"]} == {**OPEN, "done": DONE}
    assert {state: len(cell["cards"]) for state, cell in cells.items()} == dict.fromkeys([*OPEN, "done"], PER_COLUMN)
    assert all(cell["next_cursor"] is not None for cell in cells.values())
    assert (len(first), len(following), set(first) & set(following)) == (PER_COLUMN, PER_COLUMN, set())
    assert page["next_cursor"] is not None  # 300 more of Ready's 400 cards wait for the next request


@pytest.mark.skipif(not PERF, reason="measures a time budget: set BATON_PERF=1")
async def test_at_least_95_of_100_openings_of_the_1000_card_board_answer_in_under_1_second(board: Board) -> None:
    """AC-512 (R57.12, NFR-17): Lea opens the board 100 times; at least 95 openings show the first 50 cards of each
    column in under 1 second."""
    times: list[float] = []
    async with client_of(board) as client:
        for _ in range(WARM):
            assert (await client.get("/v1/board", params=board.query)).status_code == 200
        for _ in range(OPENINGS):
            started = time.perf_counter()
            answer = await client.get("/v1/board", params=board.query)
            times.append((time.perf_counter() - started) * 1000)
            assert answer.status_code == 200, answer.text
    ordered = sorted(times)
    sys.stdout.write(
        f"board openings: n={len(times)} p50={ordered[49]:.1f} ms p95={ordered[94]:.1f} ms max={ordered[-1]:.1f} ms\n"
    )

    assert sum(1 for elapsed in times if elapsed < BOUND_MS) >= 95, ordered[-10:]
